"""Release Autopilot command line.

    python -m autopilot release ap_checkout_v2 --risk medium   start (or resume) and run the bot
    python -m autopilot run                                    run the bot for active releases
    python -m autopilot approve ap_checkout_v2                 approve the release to everyone
    python -m autopilot rollback ap_checkout_v2                switch it off now
    python -m autopilot status                                 list releases and their events
    python -m autopilot teardown ap_checkout_v2                delete the flag + segment (testing)

`release` and `run` start the bot: an HTTP server on port 8000 (the shop posts
metrics to /metrics; GitHub posts to /webhooks/github through ngrok) and the
loop that handles GitHub events and drives releases. Stop with Ctrl+C; state
is kept in autopilot.db, so running it again resumes where it stopped. The
other commands are one-shot and talk to the running bot through autopilot.db.

GitHub is used when .env has GITHUB_TOKEN, GITHUB_REPO and
GITHUB_WEBHOOK_SECRET (and ALLOWED_APPROVERS); without them the bot runs in
CLI-only mode.
"""

import argparse
import getpass
import os
import threading
import time

import uvicorn
from dotenv import load_dotenv

from autopilot.cleanup import Cleanup
from autopilot.fix_pr import FixPR
from autopilot.engine import Engine
from autopilot.flagsmith_client import FlagsmithClient, FlagsmithError
from autopilot.github_client import GitHubClient, GitHubError
from autopilot.llm import GroqClient
from autopilot.policy import TIERS, describe, for_tier
from autopilot.pr_handler import PRHandler, git_pull
from autopilot.pr_notifier import PRNotifier
from autopilot.report import ReleaseReporter, build as build_report
from autopilot.server import create_app
from autopilot.slack import SlackClient, SlackNotifier, parse_approvers
from autopilot.store import Store

DB_PATH = "autopilot.db"


def github_settings():
    """(token, repo, secret, approvers), or None if GitHub isn't configured."""
    token, repo, secret = (os.environ.get(n, "").strip()
                           for n in ("GITHUB_TOKEN", "GITHUB_REPO", "GITHUB_WEBHOOK_SECRET"))
    if not (token and repo and secret):
        return None
    approvers = [a for a in os.environ.get("ALLOWED_APPROVERS", "").split(",") if a.strip()]
    return token, repo, secret, approvers


def slack_settings():
    """(token, signing_secret, channel, {slack_user: github_user}), or None if Slack isn't configured."""
    token, secret, channel = (os.environ.get(n, "").strip()
                              for n in ("SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "SLACK_CHANNEL_ID"))
    approvers = parse_approvers(os.environ.get("SLACK_APPROVERS", ""))
    if not (token and secret and channel and approvers):
        return None
    return token, secret, channel, approvers


def serve(store, port, github_secret=None, github_repo=None, engine=None, slack_secret=None, slack_approvers=None):
    app = create_app(store, github_secret=github_secret, github_repo=github_repo, engine=engine,
                     slack_secret=slack_secret, slack_approvers=slack_approvers)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):  # wait up to 5s for it to start
        if server.started:
            return server
        if not thread.is_alive():
            break
        time.sleep(0.1)
    raise SystemExit(f"Couldn't start the bot's server on port {port}. Is another bot running?")


def run_bot(engine, store, port, tick_seconds):
    settings = github_settings()
    handler = gh = llm = cleanup = reporter = fixes = slack = slack_client = None
    if settings:
        token, repo, secret, approvers = settings
        gh = GitHubClient(token, repo)
        try:
            llm = GroqClient.from_env()
            print(f"AI: Groq {llm.model}")
        except (RuntimeError, ValueError):
            print("AI: GROQ_API_KEY not set; PRs will get 'couldn't auto-flag' instead of a plan")
        engine.notify = PRNotifier(store, gh, llm)
        cleanup = Cleanup(store, gh, engine.fs, git_pull, approvers=approvers)
        reporter = ReleaseReporter(store, gh, llm)
        fixes = FixPR(store, gh, approvers=approvers)
        slack_config = slack_settings()
        if slack_config:
            slack_client = SlackClient(slack_config[0])
            slack = SlackNotifier(store, slack_client, slack_config[2], repo)
        handler = PRHandler(store, gh, approvers, llm=llm, fs=engine.fs, engine=engine, cleanup=cleanup,
                            fixes=fixes, slack=slack)
        server = serve(store, port, github_secret=secret, github_repo=repo, engine=engine,
                       slack_secret=slack_config[1] if slack_config else None,
                       slack_approvers=slack_config[3] if slack_config else None)
        print(f"GitHub: watching {repo}; approvers: {', '.join(approvers) or 'NONE (nobody can approve)'}")
        print(f"        webhook endpoint http://127.0.0.1:{port}/webhooks/github "
              f"(expose it with: ngrok http {port})")
        if slack_config:
            print(f"Slack: approval requests go to channel {slack_config[2]}; buttons arrive at /slack/actions; "
                  f"{len(slack_config[3])} Slack approver(s) linked")
        else:
            print("Slack: off (set SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, SLACK_CHANNEL_ID, SLACK_APPROVERS to turn it on)")
    else:
        server = serve(store, port, engine=engine)
        print("GitHub not configured (needs GITHUB_TOKEN, GITHUB_REPO, GITHUB_WEBHOOK_SECRET in .env): CLI-only mode")
    print(f"Dashboard: http://localhost:{port}/dashboard (this computer only)")
    print(f"Bot running: metrics at http://127.0.0.1:{port}/metrics, tick every {tick_seconds:g}s. "
          "Ctrl+C to stop (state is kept).")
    idle_reported = False
    try:
        while True:
            if handler:
                try:
                    handler.process_pending()
                except GitHubError as e:  # never crash the loop on a GitHub hiccup
                    print(f"GitHub error, will retry: {e}")
            try:
                engine.tick_all()
            except FlagsmithError as e:  # never crash the loop on a Flagsmith hiccup
                print(f"Flagsmith error, will retry: {e}")
            if cleanup:
                cleanup.tick()  # handles its own GitHub/Flagsmith errors
            if fixes:
                fixes.tick()  # handles its own GitHub errors
            if reporter:
                reporter.tick()  # handles its own GitHub errors
            if slack:
                slack.tick()  # handles its own Slack errors
            idle = not store.active_releases()
            if idle and not idle_reported:
                print("No active releases. Waiting (Ctrl+C to stop)...")
            idle_reported = idle
            time.sleep(tick_seconds)
    except KeyboardInterrupt:
        print("\nstopped; run the same command again to resume")
    finally:
        server.should_exit = True
        if gh:
            gh.close()
        if slack_client:
            slack_client.close()
        if llm:
            llm.close()


def print_status(store, flag=None):
    releases = store.all_releases()
    if flag:
        releases = [r for r in releases if r["flag"] == flag]
    if not releases:
        print("No releases yet. Start one with: python -m autopilot release ap_checkout_v2 --risk medium")
        return
    for r in releases[:5]:
        print(f"#{r['id']} {r['flag']}: {r['state']}"
              + (f" (approved by {r['approved_by']})" if r["approved_by"] else "")
              + (f" (switch-off reason: {r['rollback_reason']})" if r["rollback_reason"] else ""))
        for e in store.events(r["id"])[-8:]:
            print(f"   {time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e['message']}")


def print_report(store, pr_number, post):
    release = store.release_for_pr(pr_number)
    if not release:
        print(f"No release for PR #{pr_number}.")
        return
    if release["state"] not in ("completed", "rolled_back"):
        print(f"PR #{pr_number}'s release is {release['state']}; a report is made once it completes or is switched off.")
        return
    try:
        llm = GroqClient.from_env()  # 1 Groq request, for the two opening sentences
    except (RuntimeError, ValueError):
        llm = None
    body = build_report(store, release, llm)
    print(body)
    if post:
        settings = github_settings()
        if not settings:
            print("\nNot posted: GitHub isn't configured in .env.")
            return
        with GitHubClient(settings[0], settings[1]) as gh:
            ReleaseReporter(store, gh, since=0, log=lambda m: None).post(release, body)  # exactly what was printed
        print(f"\nPosted on PR #{pr_number}.")


def main():
    p = argparse.ArgumentParser(prog="python -m autopilot", description="Release Autopilot (CLI)")
    sub = p.add_subparsers(dest="cmd", required=True)
    rel = sub.add_parser("release", help="start (or resume) a release and run the bot")
    rel.add_argument("flag")
    rel.add_argument("--risk", choices=list(TIERS), default="medium")
    for name in ("run",):
        sub.add_parser(name, help="run the bot for active releases")
    for name, helptext in (("approve", "approve the release to everyone"),
                           ("rollback", "switch the flag off now"),
                           ("teardown", "delete the flag and its segment (testing)")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("flag")
    st = sub.add_parser("status", help="show releases and recent events")
    st.add_argument("flag", nargs="?")
    rp = sub.add_parser("report", help="print a PR's release report (add --post to post it on the PR)")
    rp.add_argument("pr", type=int, help="the PR number of the release")
    rp.add_argument("--post", action="store_true", help="post it as a comment on the PR")
    for sp in sub.choices.values():
        sp.add_argument("--port", type=int, default=8000)
        sp.add_argument("--tick", type=float, default=5.0, help="engine tick in seconds")
    args = p.parse_args()

    load_dotenv()
    store = Store(DB_PATH)
    if args.cmd == "status":
        print_status(store, args.flag)
        return
    if args.cmd == "report":
        print_report(store, args.pr, args.post)
        return

    user = getpass.getuser()
    if args.cmd in ("approve", "rollback"):
        # These only record a request in autopilot.db; the running bot acts on it.
        engine = Engine(store, fs=None)
        action = engine.approve if args.cmd == "approve" else engine.request_rollback
        print(action(args.flag, by=user))
        return

    with FlagsmithClient.from_env() as fs:
        engine = Engine(store, fs)
        if args.cmd == "release":
            existing = store.latest_release(args.flag)
            if existing and existing["state"] in ("stage_0", "stage_1", "stage_2", "awaiting_approval", "full"):
                print(f"Resuming release #{existing['id']} of {args.flag} (state {existing['state']}).")
            else:
                print(f"Plan: {describe(for_tier(args.risk))}")
                engine.start_release(args.flag, for_tier(args.risk), started_by=user)
            run_bot(engine, store, args.port, args.tick)
        elif args.cmd == "run":
            run_bot(engine, store, args.port, args.tick)
        elif args.cmd == "teardown":
            typed = input(f"This deletes the flag {args.flag} and its segment from Flagsmith. "
                          f"Type the flag name to confirm: ").strip()
            if typed != args.flag:
                print("Not confirmed; nothing deleted.")
                return
            for line in engine.teardown(args.flag):
                print(" -", line)


if __name__ == "__main__":
    main()