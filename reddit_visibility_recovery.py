#!/usr/bin/env python3
"""
Weekly Reddit Visibility Recovery — AirOps fan-out script.

Called by Claude (MCP session) after Peec data is collected.
Accepts pre-built inputs so it never re-fetches Peec data mid-run.

Usage (from Claude bash tool):
    python3 reddit_visibility_recovery.py --threads-json '<json>' --brand-context '<str>'

Or import and call fan_out() directly from an inline Python block.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

AIROPS_ASYNC_URL = (
    "https://app.airops.com/public_api/airops_apps/"
    "022e7391-c1d5-4ad5-932c-fca4fa371ce3/"
    "async_execute"
    "?auth_token=FieDwlzCogfKQDkFHKvFas5oNsvY_RVlNJNVMWoButTFJU6qWm2rLoowhkuT"
)

RETRY_WAIT = 5
INTER_REQUEST_SLEEP = 1

# AirOps wraps the execution ID here — confirmed 2026-04-26
EXECUTION_UUID_PATH = ("airops_app_execution", "uuid")


# ---------------------------------------------------------------------------
# Brand context builder
# ---------------------------------------------------------------------------

_AUDIENCE_LABELS = {
    "simpleRecommendationSeeker": "simple recommendation seekers",
    "informedShopper": "informed shoppers",
    "evaluativeResearcher": "evaluative researchers",
}


def build_brand_context(profile: dict) -> str:
    audience = profile.get("audienceDistribution", {})
    audience_parts = [
        f"{v}% {_AUDIENCE_LABELS.get(k, k)}"
        for k, v in audience.items() if v > 0
    ]
    return "\n".join([
        "Brand profile",
        f"Name: {profile['name']}",
        f"Industry: {profile['industry']}",
        f"Description: {profile['occupation']}",
        f"Brand presentation: {', '.join(profile.get('brandPresentation', []))}",
        f"Products and services: {', '.join(profile.get('productsAndServices', []))}",
        f"Audience: {', '.join(audience_parts) or 'not specified'}",
    ])


# ---------------------------------------------------------------------------
# AirOps posting
# ---------------------------------------------------------------------------

def _post(thread_url: str, brand_context: str) -> tuple:
    """Returns (http_status_or_None, body_str)."""
    payload = json.dumps(
        {"inputs": {"reddit_url": thread_url, "brand_context": brand_context}}
    ).encode("utf-8")
    req = urllib.request.Request(
        AIROPS_ASYNC_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except Exception as e:
        return None, str(e)


def _extract_uuid(body: str) -> str:
    try:
        data = json.loads(body)
        node = data
        for key in EXECUTION_UUID_PATH:
            node = node.get(key, {})
        return node if isinstance(node, str) else "(uuid not found)"
    except Exception:
        return "(unparseable body)"


def fan_out(threads: list[str], brand_context: str) -> list[dict]:
    """
    Post each thread URL to AirOps /async_execute serially.
    Returns a list of result dicts with keys: url, http_status, uuid, attempt, ok.
    Never re-fetches Peec data; caller is responsible for deduplication.
    """
    results = []
    for thread_url in threads:
        status, body = _post(thread_url, brand_context)
        ok = status is not None and 200 <= status < 300

        if not ok:
            time.sleep(RETRY_WAIT)
            status, body = _post(thread_url, brand_context)
            ok = status is not None and 200 <= status < 300
            attempt = 2
        else:
            attempt = 1

        results.append({
            "url": thread_url,
            "http_status": status,
            "uuid": _extract_uuid(body) if ok else None,
            "raw_body_on_failure": body[:300] if not ok else None,
            "attempt": attempt,
            "ok": ok,
        })

        if ok:
            print(f"QUEUED   [{attempt}] {thread_url}")
            print(f"         uuid: {results[-1]['uuid']}")
        else:
            print(f"FAILED   [{attempt}] HTTP {status} | {thread_url}")
            print(f"         body: {body[:200]}")

        time.sleep(INTER_REQUEST_SLEEP)

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Fan out Reddit threads to AirOps.")
    parser.add_argument("--threads-json", required=True,
                        help='JSON array of Reddit URLs, e.g. \'["https://..."]\'')
    parser.add_argument("--brand-context", required=True,
                        help="Pre-built brand context string")
    args = parser.parse_args()

    try:
        threads = json.loads(args.threads_json)
    except json.JSONDecodeError as e:
        print(f"ERROR: --threads-json is not valid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    if not threads:
        print("No threads provided — nothing to post.")
        sys.exit(0)

    results = fan_out(threads, args.brand_context)

    queued = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]
    print(f"\nSummary: {len(queued)}/{len(results)} queued, {len(failed)} failed.")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
