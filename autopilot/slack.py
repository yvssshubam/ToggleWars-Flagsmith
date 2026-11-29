"""Slack approvals (optional): approval requests in a Slack channel, with buttons.

Off unless SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, SLACK_CHANNEL_ID and
SLACK_APPROVERS are set (and GitHub is configured).

- SlackNotifier.tick() posts one message per approval request: a proposed plan
  (Approve / Reject) and a release waiting for the go-ahead to everyone
  (Release to everyone / Switch off).
- A button press arrives at /slack/actions. The server checks Slack's request
  signature, maps the Slack user to a GitHub username (SLACK_APPROVERS), and
  queues the press as the same command a PR comment would give. The PR handler
  then runs exactly the code a PR comment runs: the same approver list, the same
  state checks (so the first approval wins), the same replies on the PR. The PR
  stays the record: every Slack press is also written there.
"""

import hashlib
import hmac
import json
import time

import httpx

from autopilot.policy import Policy

API = "https://slack.com/api"
MAX_SKEW_SECONDS = 300  # Slack's advice: reject requests older than five minutes (replays)
RETRY_SECONDS = 60
ACTIONS = {"approve": "/approve", "reject": "/reject", "switch_off": "/rollback"}


class SlackError(Exception):
    pass


# --- request checks and parsing (no network) ---------------------------------------

def verify_signature(signing_secret, body, timestamp, signature, now=None):
    """True only if `signature` is Slack's v0 HMAC of this body and the request is recent."""
    if not signing_secret or not timestamp or not signature or not signature.startswith("v0="):
        return False
    try:
        age = abs((time.time() if now is None else now) - int(timestamp))
    except ValueError:
        return False
    if age > MAX_SKEW_SECONDS:
        return False
    base = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(signing_secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def parse_approvers(text):
    """'U01AB:octocat, U02CD:hubot' -> {'U01AB': 'octocat', 'U02CD': 'hubot'}."""
    mapping = {}
    for part in (text or "").split(","):
        if ":" in part:
            slack_id, github = (s.strip() for s in part.split(":", 1))
            if slack_id and github:
                mapping[slack_id] = github
    return mapping


def parse_action(payload, approvers):
    """A button press -> (delivery_id, event) for the bot's queue, or None to ignore it.

    The event has kind "slack". `author` is the GitHub username the Slack user maps
    to, or None if they aren't on SLACK_APPROVERS."""
    if not isinstance(payload, dict) or payload.get("type") != "block_actions":
        return None
    actions = payload.get("actions") or []
    if not actions:
        return None
    action = actions[0]
    command = ACTIONS.get(action.get("action_id"))
    if command is None:
        return None  # e.g. the "View PR" link button
    try:
        number = int(action.get("value", ""))
    except ValueError:
        return None
    user = (payload.get("user") or {}).get("id", "")
    event = {"kind": "slack", "number": number, "body": command, "author": approvers.get(user),
             "slack_user": user, "response_url": payload.get("response_url", "")}
    delivery = f"slack:{user}:{action.get('action_ts') or time.time()}"
    return delivery, event


# --- Slack Web API ---------------------------------------------------------------

class SlackClient:
    def __init__(self, token, http=None):
        self.http = http or httpx.Client(timeout=10)
        self.token = token

    def post_message(self, channel, text, blocks):
        """Post to a channel. Returns the message ts."""
        try:
            r = self.http.post(f"{API}/chat.postMessage", json={"channel": channel, "text": text, "blocks": blocks},
                               headers={"Authorization": f"Bearer {self.token}"})
        except httpx.HTTPError as e:
            raise SlackError(f"chat.postMessage: no response ({type(e).__name__})") from e
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("ok"):
            raise SlackError(f"chat.postMessage failed: {body.get('error') or r.status_code}")
        return body.get("ts")

    def respond(self, response_url, message):
        """Reply through a button press's response_url (ephemeral or replacing the message)."""
        if not response_url.startswith("https://hooks.slack.com/"):
            raise SlackError("response_url isn't a Slack URL")
        try:
            r = self.http.post(response_url, json=message)
        except httpx.HTTPError as e:
            raise SlackError(f"response_url: no response ({type(e).__name__})") from e
        if r.status_code != 200:
            raise SlackError(f"response_url failed: {r.status_code}")

    def close(self):
        self.http.close()


# --- messages --------------------------------------------------------------------

def _pr_link(repo, number, title):
    title = (title or "").replace("<", "").replace(">", "").replace("|", "/")
    return f"<https://github.com/{repo}/pull/{number}|PR #{number}{': ' + title if title else ''}>"


def _rule(policy):
    return (f"Staff, then 5%, then 25% of users, {policy.soak_seconds}s per stage, then a second approval "
            f"for everyone. Switch off if new-path errors go above the old path + "
            f"{policy.max_error_increase_pp:g} pts or above {policy.max_error_rate_pct:g}%, "
            f"or p95 goes above {policy.max_p95_ratio:g}x the old path.")


def _button(text, action_id, number, style=None, confirm=None):
    b = {"type": "button", "text": {"type": "plain_text", "text": text}, "action_id": action_id,
         "value": str(number)}
    if style:
        b["style"] = style
    if confirm:
        b["confirm"] = {"title": {"type": "plain_text", "text": "Are you sure?"},
                        "text": {"type": "mrkdwn", "text": confirm},
                        "confirm": {"type": "plain_text", "text": text},
                        "deny": {"type": "plain_text", "text": "Cancel"}}
    return b


def _view(repo, number):
    return {"type": "button", "text": {"type": "plain_text", "text": "View PR"}, "action_id": "view_pr",
            "url": f"https://github.com/{repo}/pull/{number}"}


def plan_message(repo, release, policy, plan):
    number, flag = release["pr_number"], release["flag"]
    fix = plan.get("kind") == "fix"
    what = "Fix PR waiting for approval" if fix else "Release plan waiting for approval"
    text = f"{what}: {flag} ({policy.tier} risk), PR #{number}"
    lines = [f"*{_pr_link(repo, number, plan.get('title'))}*",
             f"Flag `{flag}` · risk *{policy.tier.upper()}*"]
    if plan.get("summary"):
        lines.append(plan["summary"][:1500])
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": what}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": _rule(policy)}]},
        {"type": "actions", "elements": [
            _button("Approve plan", "approve", number, "primary",
                    "The bot creates the flag (off) and commits the wrapper to the PR. "
                    "Nothing reaches users until the PR is merged."),
            _button("Reject", "reject", number, "danger") if not fix else None,
            _view(repo, number)]},
    ]
    blocks[-1]["elements"] = [e for e in blocks[-1]["elements"] if e]
    return text, blocks


def release_message(repo, release, plan, evidence):
    number, flag = release["pr_number"], release["flag"]
    text = f"Release to everyone? {flag}, PR #{number}"
    lines = [f"*{_pr_link(repo, number, plan.get('title'))}*",
             f"Flag `{flag}`: all stages healthy (staff, 5%, 25%)."]
    if evidence:
        lines.append(f"Conversion (computed by Release Autopilot): {evidence}")
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": "Release to everyone?"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
        {"type": "actions", "elements": [
            _button("Release to everyone", "approve", number, "primary",
                    "The flag goes on for every user within a few seconds."),
            _button("Switch off", "switch_off", number, "danger",
                    "The flag goes off for everyone; all users get the old code."),
            _view(repo, number)]},
    ]
    return text, blocks


# --- the notifier ------------------------------------------------------------------

class SlackNotifier:
    def __init__(self, store, slack, channel, repo, clock=time.time, log=print, since=None):
        self.store, self.slack, self.channel, self.repo = store, slack, channel, repo
        self.clock, self.log = clock, log
        self.since = clock() if since is None else since  # only requests that come up while the bot runs
        self._next_try = {}

    def tick(self):
        for release in self.store.releases_in(("proposed", "awaiting_approval")):
            if not release.get("pr_number") or release["updated_at"] < self.since:
                continue
            if release["state"] == "awaiting_approval" and release.get("approved_by"):
                continue  # already approved; the engine acts on its next tick
            plan = json.loads(release.get("plan") or "{}")
            key = f"{release['state']}:{plan.get('updates', 0)}" if release["state"] == "proposed" \
                else release["state"]
            events = self.store.events(release["id"])
            if any(e["kind"] == "slack_posted" and json.loads(e["data"] or "{}").get("key") == key for e in events):
                continue
            if self.clock() < self._next_try.get((release["id"], key), 0):
                continue
            policy = Policy(**json.loads(release["policy"]))
            if release["state"] == "proposed":
                text, blocks = plan_message(self.repo, release, policy, plan)
                what = "plan approval"
            else:
                ask = next((e for e in reversed(events) if e["kind"] == "awaiting_approval"), None)
                evidence = ask["message"].split(" | ", 1)[1] if ask and " | " in ask["message"] else ""
                text, blocks = release_message(self.repo, release, plan, evidence)
                what = "release to everyone"
            try:
                ts = self.slack.post_message(self.channel, text, blocks)
            except SlackError as e:
                self._next_try[(release["id"], key)] = self.clock() + RETRY_SECONDS
                self.log(f"[slack] couldn't post the {what} request for {release['flag']} ({e}); will retry")
                continue
            self.store.add_event(release["id"], "slack_posted", f"{what} request posted in Slack",
                                 {"key": key, "ts": ts})
            self.log(f"[slack] {what} request for {release['flag']} (PR #{release['pr_number']}) posted")

    def feedback(self, event, result):
        """Tell the person who pressed the button what happened (only they see it)."""
        number, command = event["number"], event["body"]
        release = self.store.release_for_pr(number)
        if result == "slack_not_authorised":
            text = ("Your Slack account isn't linked to a GitHub approver (SLACK_APPROVERS), "
                    "so nothing changed.")
        elif result in ("approved", "fix_approved"):
            text = (f"Plan approved. Flag created off and the wrapper committed to PR #{number}. "
                    "Merge the PR to start the rollout." if result == "approved" else
                    f"Fix approved. Merge PR #{number} to restart the rollout from staff.")
        elif result == "rejected":
            text = f"Plan rejected. Nothing was created in Flagsmith (PR #{number})."
        elif result == "rollout:/approve" and release and release.get("approved_by") == event.get("author"):
            text = f"Released to everyone. The flag goes on within a few seconds (PR #{number})."
        elif result == "rollout:/approve" and release and release.get("approved_by"):
            first = release["approved_by"]
            text = (f"Already approved by {'the dashboard' if first == 'dashboard' else '@' + first.lstrip('@')}; "
                    f"your press changed nothing (PR #{number}).")
        elif result == "rollout:/rollback":
            text = f"Switch-off requested. The flag goes off for everyone within a few seconds (PR #{number})."
        elif result == "not_authorised":
            text = "Your GitHub account isn't on the approver list (ALLOWED_APPROVERS), so nothing changed."
        else:
            text = f"Nothing changed: nothing on PR #{number} was waiting for that. The PR has the details."
        done = result in ("approved", "fix_approved", "rejected", "rollout:/rollback") or \
            (result == "rollout:/approve" and bool(release and release.get("approved_by")))
        try:
            self.slack.respond(event["response_url"], {"response_type": "ephemeral", "replace_original": False,
                                                       "text": text})
            if done:  # take the buttons away so nobody presses them again
                who = f"@{event['author']}" if event.get("author") else "someone"
                self.slack.respond(event["response_url"], {
                    "replace_original": True,
                    "text": f"Handled in Slack (pressed by {who}): {text}"})
        except (SlackError, KeyError) as e:
            self.log(f"[slack] couldn't reply to the button press on PR #{number} ({e})")