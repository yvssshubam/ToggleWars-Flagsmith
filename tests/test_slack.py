"""Slack approvals: signature checks, parsing, the endpoint, the approval-request
messages, and button presses going through the same code as PR comments.
Slack, GitHub, Flagsmith and the AI are faked; the store, the PR handler and the
server are the real ones."""

import hashlib
import hmac
import json
from dataclasses import asdict
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from autopilot.policy import for_tier
from autopilot.server import create_app
from autopilot.slack import (SlackError, SlackNotifier, parse_action, parse_approvers, plan_message,
                             verify_signature)
from autopilot.store import Store
from tests.test_plan_flow import comment, opened, send, setup
from tests.test_github import REPO

SECRET = "slack-signing-secret"
NOW = 1_800_000_000
RESPONSE_URL = "https://hooks.slack.com/actions/T1/1/abc"


def slack_sign(body, ts=NOW, secret=SECRET):
    base = b"v0:" + str(ts).encode() + b":" + body
    return "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


def press(action_id="approve", number=7, user="U1", ts="1.1"):
    return {"type": "block_actions", "user": {"id": user}, "response_url": RESPONSE_URL,
            "actions": [{"action_id": action_id, "value": str(number), "action_ts": ts}]}


class FakeSlack:
    def __init__(self, fail=False):
        self.posts, self.responses, self.fail = [], [], fail

    def post_message(self, channel, text, blocks):
        if self.fail:
            raise SlackError("channel_not_found")
        self.posts.append((channel, text, blocks))
        return f"ts{len(self.posts)}"

    def respond(self, url, message):
        self.responses.append((url, message))


# --- checks and parsing ----------------------------------------------------------------

def test_signature_checks():
    body = b"payload=%7B%7D"
    assert verify_signature(SECRET, body, str(NOW), slack_sign(body), now=NOW)
    assert verify_signature(SECRET, body, str(NOW), slack_sign(body), now=NOW + 299)
    assert not verify_signature(SECRET, body, str(NOW), slack_sign(body), now=NOW + 301)  # replayed
    assert not verify_signature(SECRET, body, str(NOW), slack_sign(body, secret="other"), now=NOW)
    assert not verify_signature(SECRET, body + b"x", str(NOW), slack_sign(body), now=NOW)  # body changed
    assert not verify_signature(SECRET, body, None, slack_sign(body), now=NOW)
    assert not verify_signature(SECRET, body, "abc", slack_sign(body), now=NOW)
    assert not verify_signature(SECRET, body, str(NOW), None, now=NOW)
    assert not verify_signature("", body, str(NOW), slack_sign(body, secret=""), now=NOW)  # not configured


def test_parse_approvers():
    assert parse_approvers(" U1:octocat , U2: hubot,bad,:x,U3:") == {"U1": "octocat", "U2": "hubot"}
    assert parse_approvers("") == {}


def test_parse_action_maps_buttons_to_pr_commands():
    approvers = {"U1": "yvssshubam"}
    delivery, ev = parse_action(press("approve"), approvers)
    assert ev == {"kind": "slack", "number": 7, "body": "/approve", "author": "yvssshubam",
                  "slack_user": "U1", "response_url": RESPONSE_URL}
    assert delivery == "slack:U1:1.1"
    assert parse_action(press("reject"), approvers)[1]["body"] == "/reject"
    assert parse_action(press("switch_off"), approvers)[1]["body"] == "/rollback"
    assert parse_action(press("approve", user="U9"), approvers)[1]["author"] is None  # not linked
    assert parse_action(press("view_pr"), approvers) is None  # the link button
    assert parse_action({"type": "view_submission"}, approvers) is None
    bad = press()
    bad["actions"][0]["value"] = "x"
    assert parse_action(bad, approvers) is None


# --- the endpoint ----------------------------------------------------------------------

def client(store, secret=SECRET):
    app = create_app(store, slack_secret=secret, slack_approvers={"U1": "yvssshubam"},
                     log=lambda m: None, clock=lambda: NOW)
    return TestClient(app)


def post(c, payload, ts=NOW, sign_with=SECRET):
    body = urlencode({"payload": json.dumps(payload)}).encode()
    return c.post("/slack/actions", content=body, headers={
        "X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": slack_sign(body, ts, sign_with),
        "Content-Type": "application/x-www-form-urlencoded"})


def test_signed_press_is_queued_and_answered_at_once():
    store = Store(":memory:")
    r = post(client(store), press())
    assert r.status_code == 200
    queued = store.pending_github_events()
    assert len(queued) == 1 and queued[0]["event"]["body"] == "/approve"
    assert queued[0]["event"]["author"] == "yvssshubam"
    # Slack retries the same press: queued once.
    post(client(store), press())
    assert len(store.pending_github_events()) == 1


def test_bad_or_old_signature_is_rejected_and_nothing_queued():
    store = Store(":memory:")
    assert post(client(store), press(), sign_with="wrong").status_code == 401
    assert post(client(store), press(), ts=NOW - 3600).status_code == 401
    assert store.pending_github_events() == []


def test_endpoint_is_off_without_slack():
    store = Store(":memory:")
    assert post(client(store, secret=None), press()).status_code == 404


# --- approval-request messages ------------------------------------------------------------

def notifier(store, slack=None, clock=lambda: NOW):
    return SlackNotifier(store, slack or FakeSlack(), "C1", REPO, clock=clock, log=lambda m: None, since=0)


def test_proposed_plan_is_posted_once_with_approve_and_reject():
    store, gh, _, handler = setup()
    send(store, handler, opened())
    slack = FakeSlack()
    n = notifier(store, slack)
    n.tick()
    n.tick()
    assert len(slack.posts) == 1
    channel, text, blocks = slack.posts[0]
    assert channel == "C1" and "ap_big_order_discount" in text
    buttons = [e for b in blocks if b["type"] == "actions" for e in b["elements"]]
    assert [b["action_id"] for b in buttons] == ["approve", "reject", "view_pr"]
    assert buttons[0]["value"] == "7" and buttons[0]["confirm"]
    assert buttons[2]["url"] == f"https://github.com/{REPO}/pull/7"
    assert any(e["kind"] == "slack_posted" for e in store.events(store.release_for_pr(7)["id"]))


def test_updated_plan_is_posted_again():
    store, gh, _, handler = setup()
    send(store, handler, opened())
    slack = FakeSlack()
    n = notifier(store, slack)
    n.tick()
    gh.set_head("sha2", gh.sources["sha1"].replace("total *= 0.9", "total *= 0.85"))
    send(store, handler, opened(sha="sha2", action="synchronize"))
    n.tick()
    assert len(slack.posts) == 2


def test_release_to_everyone_request_carries_the_conversion():
    store = Store(":memory:", clock=lambda: NOW)
    rid = store.create_proposal(7, "ap_x", asdict(for_tier("high")), {"title": "Cheaper", "updates": 0})
    store.update_release(rid, state="awaiting_approval")
    store.add_event(rid, "awaiting_approval", "all stages healthy. Release to everyone? Waiting (cli) | "
                    "conversion new 65.5% vs old 57.1%: +8.4 pp, p < 0.001: better")
    slack = FakeSlack()
    notifier(store, slack).tick()
    text, blocks = slack.posts[0][1], slack.posts[0][2]
    body = json.dumps(blocks)
    assert "Release to everyone?" in text
    assert "+8.4 pp" in body and "computed by Release Autopilot" in body
    assert [e["action_id"] for e in blocks[-1]["elements"]] == ["approve", "switch_off", "view_pr"]
    # Once approved, it isn't posted again.
    store.request(rid, "approved_by", "someone", ("awaiting_approval",))
    store.db.execute("DELETE FROM events WHERE kind = 'slack_posted'")
    notifier(store, slack).tick()
    assert len(slack.posts) == 1


def test_old_and_cli_releases_are_not_posted():
    store = Store(":memory:", clock=lambda: 100)
    store.create_proposal(7, "ap_old", asdict(for_tier("low")), {})
    slack = FakeSlack()
    SlackNotifier(store, slack, "C1", REPO, clock=lambda: 200, log=lambda m: None, since=150).tick()
    assert slack.posts == []  # proposed before the bot started


def test_slack_failure_is_retried_later_not_crashed():
    store, gh, _, handler = setup()
    send(store, handler, opened())
    t = [NOW]
    slack = FakeSlack(fail=True)
    n = notifier(store, slack, clock=lambda: t[0])
    n.tick()
    slack.fail = False
    n.tick()
    assert slack.posts == []  # waits before retrying
    t[0] += 61
    n.tick()
    assert len(slack.posts) == 1


def test_fix_plan_has_no_reject_button():
    store = Store(":memory:")
    rid = store.create_proposal(8, "ap_x", asdict(for_tier("high")), {"kind": "fix"})
    release = store.get_release(rid)
    _, blocks = plan_message(REPO, release, for_tier("high"), {"kind": "fix"})
    assert [e["action_id"] for e in blocks[-1]["elements"]] == ["approve", "view_pr"]


# --- presses go through the PR comment code ---------------------------------------------------

def slack_press(action_id="approve", user="U1", ts="1.1"):
    return parse_action(press(action_id, user=user, ts=ts), {"U1": "yvssshubam", "U2": "stranger"})


def wired():
    store, gh, llm, handler = setup()
    slack = FakeSlack()
    handler.slack = notifier(store, slack)
    send(store, handler, opened())
    return store, gh, handler, slack


def queue(store, handler, parsed):
    store.add_github_event(*parsed)
    handler.process_pending()


def test_slack_approve_does_exactly_what_a_pr_approve_does():
    store, gh, handler, slack = wired()
    queue(store, handler, slack_press())
    release = store.release_for_pr(7)
    assert release["state"] == "pending_merge" and handler.fake_fs.created  # flag created, wrapper committed
    assert len(gh.commits) == 1
    bodies = [b for _, b in gh.comments]
    assert "@yvssshubam pressed **Approve** in Slack." in bodies  # the PR is the record
    assert any("Plan approved by @yvssshubam" in b for b in bodies)
    ephemeral, replaced = slack.responses[0][1], slack.responses[1][1]
    assert ephemeral["response_type"] == "ephemeral" and "Plan approved" in ephemeral["text"]
    assert replaced["replace_original"] is True and "@yvssshubam" in replaced["text"]  # buttons gone


def test_second_press_is_a_no_op_first_approval_wins():
    store, gh, handler, slack = wired()
    queue(store, handler, slack_press(ts="1.1"))
    queue(store, handler, slack_press(ts="1.2"))
    assert len(gh.commits) == 1
    assert "Nothing changed" in slack.responses[-1][1]["text"]
    assert any("already approved by @yvssshubam" in b for _, b in gh.comments)


def test_slack_user_not_linked_changes_nothing_and_is_told_privately():
    store, gh, handler, slack = wired()
    before = len(gh.comments)
    queue(store, handler, slack_press(user="U9"))
    assert store.release_for_pr(7)["state"] == "proposed"
    assert len(gh.comments) == before  # nothing written on the PR for a stranger
    assert "isn't linked" in slack.responses[-1][1]["text"]
    assert len(slack.responses) == 1  # buttons stay for the real approver


def test_linked_user_who_is_not_a_github_approver_is_refused_like_on_the_pr():
    store, gh, handler, slack = wired()
    queue(store, handler, slack_press(user="U2"))  # U2 -> "stranger", not on ALLOWED_APPROVERS
    assert store.release_for_pr(7)["state"] == "proposed"
    assert any("isn't on the approver list" in b for _, b in gh.comments)
    assert "ALLOWED_APPROVERS" in slack.responses[-1][1]["text"]


def test_slack_reject():
    store, gh, handler, slack = wired()
    queue(store, handler, slack_press("reject"))
    assert store.release_for_pr(7)["state"] == "rejected"
    assert "Plan rejected" in slack.responses[0][1]["text"]


def test_slack_release_to_everyone_and_switch_off_use_the_engine():
    store, gh, handler, slack = wired()

    class FakeEngine:
        def __init__(self):
            self.calls = []

        def approve(self, flag, by):
            self.calls.append(("approve", flag, by))
            store.request(store.release_for_pr(7)["id"], "approved_by", by, ("awaiting_approval",))
            return f"approved by {by}; the engine releases to everyone on its next tick"

        def request_rollback(self, flag, by):
            self.calls.append(("rollback", flag, by))
            return "rollback requested"

    handler.engine = engine = FakeEngine()
    store.update_release(store.release_for_pr(7)["id"], state="awaiting_approval")
    queue(store, handler, slack_press("approve"))
    assert engine.calls[-1] == ("approve", "ap_big_order_discount", "yvssshubam")
    assert "Released to everyone" in slack.responses[-2][1]["text"]
    queue(store, handler, slack_press("switch_off", ts="2.0"))
    assert engine.calls[-1] == ("rollback", "ap_big_order_discount", "@yvssshubam")
    assert "Switch-off requested" in slack.responses[-2][1]["text"]


def test_handler_without_slack_still_handles_presses():
    store, gh, llm, handler = setup()
    send(store, handler, opened())
    queue(store, handler, slack_press())
    assert store.release_for_pr(7)["state"] == "pending_merge"


def test_pr_comments_still_work_alongside():
    store, gh, handler, slack = wired()
    send(store, handler, comment("/approve"))
    assert store.release_for_pr(7)["state"] == "pending_merge"
    assert slack.responses == []  # no Slack reply for a PR comment


# --- the Web API client (HTTP faked) ----------------------------------------------------------

def test_slack_client_posts_and_reports_errors():
    import httpx
    import pytest
    from autopilot.slack import SlackClient
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/api/chat.postMessage":
            ok = json.loads(request.content)["channel"] == "C1"
            return httpx.Response(200, json={"ok": ok, "ts": "1.2"} if ok else {"ok": False, "error": "channel_not_found"})
        return httpx.Response(200, text="ok")

    c = SlackClient("xoxb-test", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.post_message("C1", "hi", []) == "1.2"
    assert seen[0].headers["authorization"] == "Bearer xoxb-test"
    with pytest.raises(SlackError, match="channel_not_found"):
        c.post_message("C2", "hi", [])
    c.respond(RESPONSE_URL, {"text": "x"})
    with pytest.raises(SlackError):
        c.respond("https://evil.example/x", {"text": "x"})  # only Slack's own reply URLs


def test_release_report_says_the_approvals_came_from_slack():
    from autopilot.report import facts
    clock = [NOW]
    store = Store(":memory:", clock=lambda: clock[0])
    rid = store.create_proposal(7, "ap_x", asdict(for_tier("high")), {"approved_by": "yvssshubam"})
    store.add_event(rid, "slack_pressed", "Approve pressed in Slack by @yvssshubam",
                    {"by": "yvssshubam", "command": "/approve"})
    clock[0] += 2
    store.add_event(rid, "plan_approved", "plan approved by @yvssshubam", {"by": "yvssshubam"})
    clock[0] += 600
    store.add_event(rid, "approved", "release to everyone approved by yvssshubam", {"by": "yvssshubam"})
    approvals = {what: how for what, _, _, how in facts(store, store.get_release(rid))["approvals"]}
    assert approvals["Release plan"] == "Slack button"
    assert approvals["Release to everyone"] == "`/approve` on the PR"  # no Slack press just before it


def test_release_press_after_someone_else_approved_says_so():
    store, gh, handler, slack = wired()

    class FakeEngine:
        def approve(self, flag, by):
            return "already approved by dashboard"

    handler.engine = FakeEngine()
    rid = store.release_for_pr(7)["id"]
    store.update_release(rid, state="awaiting_approval")
    store.request(rid, "approved_by", "dashboard", ("awaiting_approval",))  # the dashboard button won
    queue(store, handler, slack_press("approve"))
    ephemeral = slack.responses[0][1]["text"]
    assert "Already approved by the dashboard" in ephemeral and "changed nothing" in ephemeral
    assert "Released to everyone" not in ephemeral