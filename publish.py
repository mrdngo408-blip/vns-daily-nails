"""
Posts the newest generated post(s) to Instagram through the official
Instagram API with Instagram Login (Business or Creator account, no Facebook Page needed).
The 60-day login token is renewed automatically about every 3 weeks and stored
encrypted in secure/ig_token.enc (the key is derived from the IG_ACCESS_TOKEN secret).

- Feed post: the 4:5 version + full caption with 5 hashtags
- Story: the full 9:16 version (turn off with POST_STORY=0)
- Facebook Page: same 4:5 image + caption (turn off with POST_FACEBOOK=0)
- Facebook Page Story: the full 9:16 version (turn off with POST_FB_STORY=0)

Environment:
  IG_ACCESS_TOKEN               required (if missing, posting is skipped)
  IG_USER_ID                    optional (default "me")
  POST_NOW=1                    post even for manual runs
  POST_STORY                    "1" (default) or "0"
  GRAPH_VERSION                 default v23.0
"""

import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from posting_schedule import PACIFIC as TZ

ROOT = Path(__file__).resolve().parent
POSTS_JSON = ROOT / "docs" / "posts.json"
LAST_RUN = ROOT / ".last_run.json"

SECRET_TOKEN = os.getenv("IG_ACCESS_TOKEN", "").strip()
# Instagram-login tokens start with "IG" and use graph.instagram.com (60 days, auto-renewed).
# Facebook / system-user tokens (never expire) use graph.facebook.com with the IG business account ID.
IG_LOGIN = SECRET_TOKEN.startswith("IG")
GRAPH_HOST = "https://graph.instagram.com" if IG_LOGIN else "https://graph.facebook.com"
GRAPH = f"{GRAPH_HOST}/{os.getenv('GRAPH_VERSION', 'v23.0')}"
# Instagram-login tokens always post as "me"; Facebook tokens need the IG business account ID.
IG_USER = "me" if IG_LOGIN else os.getenv("IG_USER_ID", "").strip()
TOKEN_FILE = ROOT / "secure" / "ig_token.enc"
TOKEN = SECRET_TOKEN


class MetaAPIError(RuntimeError):
    def __init__(self, platform, status, body):
        self.status = status
        super().__init__(f"{platform} API error {status}: {body}")


class PublicationUncertain(RuntimeError):
    """Meta may have published the media without returning a usable receipt."""


def confirmed_publish(request, *id_fields):
    try:
        result = request()
        for field in id_fields:
            if result.get(field):
                return result[field]
        raise ValueError("Meta returned no publication ID")
    except MetaAPIError as exc:
        if 400 <= exc.status < 500 and exc.status != 408:
            raise
        raise PublicationUncertain(f"Meta publication outcome is unknown (HTTP {exc.status}).") from None
    except (OSError, ValueError, AttributeError) as exc:
        raise PublicationUncertain(f"Meta publication outcome is unknown ({type(exc).__name__}).") from None


# ---------------------------------------------------------------- token storage
def _fernet():
    import base64, hashlib
    from cryptography.fernet import Fernet
    key = hashlib.sha256(("vns-ig-token|" + SECRET_TOKEN).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def load_token():
    """Use the renewed token if we have one that matches the current secret."""
    global TOKEN
    if TOKEN_FILE.exists():
        try:
            data = json.loads(_fernet().decrypt(TOKEN_FILE.read_bytes()))
            TOKEN = data["token"]
            return data.get("saved", "")
        except Exception:  # noqa: BLE001  (secret was replaced -> start fresh from it)
            print("Stored Instagram token doesn't match the current secret - using the secret.")
    return ""


def save_token(token):
    TOKEN_FILE.parent.mkdir(exist_ok=True)
    payload = json.dumps({"token": token, "saved": dt.datetime.now(TZ).isoformat(timespec="seconds")})
    TOKEN_FILE.write_bytes(_fernet().encrypt(payload.encode()))


def maybe_refresh(saved):
    """Renew the 60-day token if it's older than ~3 weeks (or age unknown)."""
    global TOKEN
    try:
        if saved and (dt.datetime.now(TZ) - dt.datetime.fromisoformat(saved)).days < 20:
            return
        url = f"{GRAPH_HOST}/refresh_access_token?" + urllib.parse.urlencode(
            {"grant_type": "ig_refresh_token", "access_token": TOKEN})
        with urllib.request.urlopen(url, timeout=60) as r:
            new = json.loads(r.read()).get("access_token")
        if new:
            TOKEN = new
            save_token(new)
            print("Instagram login renewed for another 60 days.")
    except urllib.error.HTTPError as e:
        # a brand-new token can't be renewed in its first 24 hours - that's fine
        print(f"Token renewal skipped (HTTP {e.code}); will try again next run.")
    except Exception as e:  # noqa: BLE001
        print(f"Token renewal skipped ({type(e).__name__}); will try again next run.")


def api(method, path, params):
    params = dict(params, access_token=TOKEN)
    data = urllib.parse.urlencode(params).encode()
    url = f"{GRAPH}/{path}"
    if method == "GET":
        req = urllib.request.Request(url + "?" + data.decode())
    else:
        req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        for t in (TOKEN, SECRET_TOKEN):
            body = body.replace(t, "***") if t else body
        raise MetaAPIError("Instagram", e.code, body[:400]) from None


def _use_host(host):
    global GRAPH_HOST, GRAPH
    GRAPH_HOST = host
    GRAPH = f"{host}/{os.getenv('GRAPH_VERSION', 'v23.0')}"


def check_account():
    """Work out which Instagram server + account ID this token works with."""
    fb, ig = "https://graph.facebook.com", "https://graph.instagram.com"
    attempts = []
    if IG_USER:
        attempts.append((fb, IG_USER, {"fields": "username"}))
    attempts.append((ig, "me", {"fields": "user_id,username"}))
    attempts.append((fb, "me/accounts", None))
    for host, obj, params in attempts:
        _use_host(host)
        try:
            if params is None:
                return find_ig_account()
            info = api("GET", obj, params)
            print(f"Posting as @{info.get('username')} via {host.split('//')[1]}")
            return obj
        except Exception as e:  # noqa: BLE001
            print(f"  {host.split('//')[1]} / {obj}: no ({str(e)[:110]})")
    raise RuntimeError("This token can't reach the Instagram account - it may be missing publish permission.")


def find_ig_account():
    """For Facebook/system-user tokens: find the Instagram business account automatically."""
    data = api("GET", "me/accounts", {"fields": "name,instagram_business_account{id,username}"})
    for page in data.get("data", []):
        ig = page.get("instagram_business_account")
        if ig:
            print(f"Using Instagram account @{ig.get('username', '?')} (via page {page.get('name')})")
            return ig["id"]
    raise RuntimeError("No Instagram business account found for this token - add IG_USER_ID secret.")


def wait_ready(container_id):
    for _ in range(30):
        st = api("GET", container_id, {"fields": "status_code"}).get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram could not process the image (status {st})")
        time.sleep(5)
    raise RuntimeError("Instagram took too long to process the image")


LOCATION_ID = os.getenv("IG_LOCATION_ID", "").strip() or os.getenv("FB_PAGE_ID", "").strip()


def _create_container(params):
    """Try with location + alt text; if Instagram rejects them, drop them one at a time (never lose the post)."""
    tries = [params,
             {k: v for k, v in params.items() if k != "location_id"},
             {k: v for k, v in params.items() if k != "alt_text"},
             {k: v for k, v in params.items() if k not in ("location_id", "alt_text")}]
    seen, last = [], None
    for t in tries:
        if t in seen:
            continue
        seen.append(t)
        try:
            cid = api("POST", f"{IG_USER}/media", t)["id"]
            dropped = [k for k in ("location_id", "alt_text") if k in params and k not in t]
            if dropped:
                print(f"  Instagram didn't accept {', '.join(dropped)} - posted without it.")
            return cid
        except RuntimeError as e:
            last = e
    raise last


def publish(image_url, caption=None, story=False, alt_text=None):
    params = {"image_url": image_url}
    if story:
        params["media_type"] = "STORIES"
    else:
        params["caption"] = caption
        if LOCATION_ID:
            params["location_id"] = LOCATION_ID
        if alt_text:
            params["alt_text"] = alt_text
    container = _create_container(params)
    wait_ready(container)
    return confirmed_publish(
        lambda: api("POST", f"{IG_USER}/media_publish", {"creation_id": container}), "id"
    )


def public_url(rel_path):
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.getenv("GITHUB_REF_NAME", "main")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/docs/{rel_path}"


def wait_for_slot(publish_at):
    if not publish_at:
        return
    target = dt.datetime.fromisoformat(publish_at)
    now = dt.datetime.now(TZ)
    seconds = (target - now).total_seconds()
    if seconds > 0:
        print(f"WAITING target={target.isoformat()} seconds={seconds:.0f}", flush=True)
        time.sleep(seconds)


# ---------------------------------------------------------------- Facebook Page
FB_GRAPH = f"https://graph.facebook.com/{os.getenv('GRAPH_VERSION', 'v23.0')}"
_PAGE = None


def fb_call(method, path, params, token):
    data = urllib.parse.urlencode(dict(params, access_token=token)).encode()
    url = f"{FB_GRAPH}/{path}"
    req = urllib.request.Request(url + "?" + data.decode()) if method == "GET" else \
        urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        for t in (token, TOKEN, SECRET_TOKEN):
            body = body.replace(t, "***") if t else body
        raise MetaAPIError("Facebook", e.code, body[:400]) from None


def facebook_page():
    """Find the salon's Facebook Page (the one linked to the Instagram account) and its posting token."""
    global _PAGE
    if _PAGE is None:
        _PAGE = False
        try:
            pages = fb_call("GET", "me/accounts",
                            {"fields": "id,name,access_token,instagram_business_account"}, SECRET_TOKEN).get("data", [])
        except Exception as e:  # noqa: BLE001
            print(f"Facebook Page lookup failed: {str(e)[:150]}")
            pages = []
        want = os.getenv("FB_PAGE_ID", "").strip()
        exact = [pg for pg in pages if want and pg.get("id") == want]
        linked = [pg for pg in pages if (pg.get("instagram_business_account") or {}).get("id") == IG_USER]
        pick = (exact or linked or pages or [None])[0]
        if pick and pick.get("access_token"):
            _PAGE = pick
            print(f"Facebook Page: {pick.get('name')}")
        else:
            print("Facebook Page not connected yet (token needs pages_manage_posts) - skipping Facebook.")
    return _PAGE or None


def post_to_facebook(p):
    page = facebook_page()
    if not page:
        raise RuntimeError("Facebook Page connection is unavailable.")
    base = {"url": public_url(p["feed_image"]), "caption": p["full_caption"], "published": "true"}
    extra = {}
    if p.get("alt_text"):
        extra["alt_text_custom"] = p["alt_text"]
    extra["place"] = page["id"]
    options = [extra, {k: v for k, v in extra.items() if k != "place"}, {}]
    unique_options = [op for i, op in enumerate(options) if op not in options[:i]]
    for index, opt in enumerate(unique_options):
        try:
            post_id = confirmed_publish(
                lambda: fb_call("POST", f"{page['id']}/photos", {**base, **opt}, page["access_token"]),
                "post_id", "id",
            )
            if opt != extra:
                print(f"  Facebook didn't accept {', '.join(k for k in extra if k not in opt)} - posted without it.")
            return post_id
        except MetaAPIError as exc:
            if exc.status != 400 or index == len(unique_options) - 1:
                raise


def post_fb_story(p):
    """Facebook Page Story with the full 9:16 image (upload unpublished photo, then publish as a story)."""
    page = facebook_page()
    if not page:
        raise RuntimeError("Facebook Page connection is unavailable.")
    photo = fb_call("POST", f"{page['id']}/photos",
                    {"url": public_url(p["image"]), "published": "false"}, page["access_token"])
    return confirmed_publish(
        lambda: fb_call("POST", f"{page['id']}/photo_stories", {"photo_id": photo["id"]}, page["access_token"]),
        "post_id", "id", "success",
    )


DESTINATIONS = {
    "instagram_feed": ("instagram", "feed_id", "error"),
    "instagram_story": ("instagram", "story_id", "story_error"),
    "facebook_feed": ("facebook", "post_id", "error"),
    "facebook_story": ("facebook", "story_id", "story_error"),
}


def has_receipt(post, destination):
    platform, receipt, _ = DESTINATIONS[destination]
    return bool((post.get(platform) or {}).get(receipt))


def can_attempt(post, destination):
    return (not has_receipt(post, destination)
            and destination not in post.get("publication_pending", {}))


def eligible_destinations(post):
    if not has_receipt(post, "instagram_feed"):
        return ["instagram_feed"] if can_attempt(post, "instagram_feed") else []
    destinations = []
    if os.getenv("POST_STORY", "1") != "0" and can_attempt(post, "instagram_story"):
        destinations.append("instagram_story")
    if os.getenv("POST_FACEBOOK", "1") != "0":
        if can_attempt(post, "facebook_feed"):
            destinations.append("facebook_feed")
        if (os.getenv("POST_FB_STORY", "1") != "0" and has_receipt(post, "facebook_feed")
                and can_attempt(post, "facebook_story")):
            destinations.append("facebook_story")
    return destinations


def save_checkpoint(posts, label):
    """Persist the attempt before Meta receives it, and the receipt after Meta confirms it."""
    POSTS_JSON.write_text(json.dumps(posts, indent=2, ensure_ascii=False))
    if os.getenv("PERSIST_PUBLICATION") == "1":
        subprocess.run(["git", "add", "docs/posts.json"], cwd=ROOT, check=True)
        subprocess.run(["git", "commit", "-m", label], cwd=ROOT, check=True)
        subprocess.run(["git", "push"], cwd=ROOT, check=True)


def attempt_publication(posts, post, destination, send):
    if not can_attempt(post, destination):
        print(f"SKIPPED destination={destination} post={post['id']}: "
              "already published or awaiting review.")
        return True

    platform, receipt, error = DESTINATIONS[destination]
    pending = post.setdefault("publication_pending", {})
    pending[destination] = dt.datetime.now(TZ).isoformat(timespec="seconds")
    save_checkpoint(posts, f"Reserve {destination} for {post['id']}")
    result = post.get(platform) or {}
    post[platform] = result
    try:
        result[receipt] = send()
    except Exception as exc:  # noqa: BLE001
        result[error] = str(exc)[:300]
        if isinstance(exc, PublicationUncertain):
            print(f"FAILED destination={destination} post={post['id']}: {exc} Review Meta before retrying.")
        else:
            del pending[destination]
            print(f"FAILED destination={destination} post={post['id']}: {exc}")
        ok = False
    else:
        del pending[destination]
        result.pop(error, None)
        if receipt in ("feed_id", "post_id"):
            result["posted"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
        print(f"PUBLISHED destination={destination} post={post['id']} remote_id={result[receipt]}")
        ok = True

    if not pending:
        del post["publication_pending"]
    save_checkpoint(posts, f"Record {destination} result for {post['id']}")
    return ok


def send_to(post, destination):
    if destination == "instagram_feed":
        return publish(public_url(post["feed_image"]), caption=post["full_caption"], alt_text=post.get("alt_text"))
    if destination == "instagram_story":
        return publish(public_url(post["image"]), story=True)
    if destination == "facebook_feed":
        return post_to_facebook(post)
    return post_fb_story(post)


def main():
    global IG_USER
    fb_test = os.getenv("FB_TEST") == "1"
    fb_story_test = os.getenv("FB_STORY_TEST") == "1"
    if not (LAST_RUN.exists() or os.getenv("POST_LATEST") == "1" or fb_test or fb_story_test):
        print("SKIPPED publication: no post selected by this run.")
        return
    posts = json.loads(POSTS_JSON.read_text())
    if fb_test or fb_story_test:
        IG_USER = os.getenv("IG_USER_ID", "").strip()
        destination = "facebook_story" if fb_story_test else "facebook_feed"
        prerequisite = "facebook_feed" if fb_story_test else "instagram_feed"
        waiting = [p for p in posts if not p.get("test") and has_receipt(p, prerequisite)
                   and can_attempt(p, destination)]
        if fb_story_test and os.getenv("POST_FB_STORY", "1") == "0":
            print("SKIPPED publication: Facebook Stories are disabled.")
            return
        if not waiting:
            print(f"SKIPPED destination={destination}: no eligible gallery post.")
            return
        post = waiting[-1]
        if not attempt_publication(posts, post, destination, lambda: send_to(post, destination)):
            sys.exit(1)
        return

    if LAST_RUN.exists():
        run = json.loads(LAST_RUN.read_text())
    else:
        latest = [p for p in posts if not p.get("test") and can_attempt(p, "instagram_feed")]
        if not latest:
            print("SKIPPED publication: no gallery post waiting for its Instagram feed publication.")
            return
        run = {"ids": [latest[-1]["id"]], "slot": None}
    if not run.get("slot") and os.getenv("POST_NOW") != "1":
        print("SKIPPED publication: manual run without 'post to Instagram'.")
        return
    selected = [p for p in posts if p["id"] in run["ids"] and not p.get("test")]
    if not selected:
        print("FAILED publication: selected post is missing from the gallery.")
        sys.exit(1)
    active = [p for p in selected if eligible_destinations(p)]
    if not active:
        print("SKIPPED publication: selected posts are complete or awaiting manual review.")
        return
    if not SECRET_TOKEN:
        print("FAILED publication: IG_ACCESS_TOKEN is missing.")
        sys.exit(1)
    if any(destination.startswith("instagram") for p in active for destination in eligible_destinations(p)):
        print("Token type:", "Instagram login" if IG_LOGIN else "Facebook / system user")
        if IG_LOGIN:
            maybe_refresh(load_token())
        try:
            IG_USER = check_account()
        except RuntimeError as exc:
            print(f"FAILED publication: {exc}")
            sys.exit(1)

    wait_for_slot(run.get("publish_at"))
    failed = False
    for p in active:
        for destination in DESTINATIONS:
            if destination in eligible_destinations(p):
                ok = attempt_publication(posts, p, destination, lambda: send_to(p, destination))
                failed = failed or not ok
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
