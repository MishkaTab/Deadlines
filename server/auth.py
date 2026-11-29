import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from .db import db, demo

router = APIRouter()
ISSUER = "https://oauth.telegram.org"
keys = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=8)


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def session(cur, request, response, group, user):
    token = secrets.token_urlsafe(32)
    cur.execute(
        "DELETE FROM sessions WHERE digest=%s OR expires<=now()",
        (digest(request.cookies.get("sid", "")),),
    )
    cur.execute(
        "INSERT INTO sessions(digest,group_id,user_id) VALUES(%s,%s,%s)",
        (digest(token), group, user),
    )
    response.set_cookie(
        "sid",
        token,
        httponly=True,
        secure=not demo(),
        samesite="lax",
        max_age=14 * 86400,
    )


def member(cur, request, reviewer=False):
    cur.execute(
        """SELECT u.id AS user_id,u.name,m.role,g.id AS group_id,g.name AS group_name,g.timezone
        FROM sessions s JOIN memberships m USING(group_id,user_id) JOIN users u ON u.id=m.user_id
        JOIN study_groups g ON g.id=m.group_id
        WHERE s.digest=%s AND s.expires>now() AND g.is_demo=%s""",
        (digest(request.cookies.get("sid", "")), demo()),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(401, "Войдите, чтобы увидеть задания своей группы.")
    if reviewer and row["role"] != "reviewer":
        raise HTTPException(403, "Проверять объявления может только редактор группы.")
    return row


def demo_only():
    if not demo():
        raise HTTPException(404, "Страница не найдена.")


@router.get("/config")
def config():
    return {"demo": demo()}


@router.post("/demo/login/{identity}")
def demo_login(identity: str, request: Request, response: Response):
    demo_only()
    with db() as cur:
        cur.execute(
            """SELECT m.* FROM users u JOIN memberships m ON m.user_id=u.id
            JOIN study_groups g ON g.id=m.group_id WHERE u.demo_key=%s AND g.is_demo""",
            (identity,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Профиль не найден.")
        session(cur, request, response, row["group_id"], row["user_id"])
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    with db() as cur:
        cur.execute(
            "DELETE FROM sessions WHERE digest=%s",
            (digest(request.cookies.get("sid", "")),),
        )
    response.delete_cookie("sid")
    return {"ok": True}


@router.get("/auth/telegram")
def start_login():
    if demo():
        raise HTTPException(404, "В демо выберите учебный профиль.")
    state, browser, verifier = [secrets.token_urlsafe(32) for _ in range(3)]
    with db() as cur:
        cur.execute("DELETE FROM login_attempts WHERE expires<=now()")
        cur.execute(
            "INSERT INTO login_attempts(state,browser_digest,verifier) VALUES(%s,%s,%s)",
            (state, digest(browser), verifier),
        )
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    query = urlencode(
        dict(
            client_id=os.environ["TELEGRAM_CLIENT_ID"],
            response_type="code",
            scope="openid profile",
            state=state,
            redirect_uri=callback_url(),
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    )
    response = RedirectResponse(ISSUER + "/auth?" + query)
    response.set_cookie(
        "login_browser",
        browser,
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


def callback_url():
    return os.environ["PUBLIC_ORIGIN"].rstrip("/") + "/api/auth/callback"


@router.get("/auth/callback")
def finish_login(request: Request, state: str = "", code: str = ""):
    if demo():
        raise HTTPException(404, "Страница не найдена.")
    failure = RedirectResponse("/?login=failed", status_code=303)
    with db() as cur:
        cur.execute(
            """DELETE FROM login_attempts WHERE state=%s AND browser_digest=%s AND expires>now()
            RETURNING verifier""",
            (state, digest(request.cookies.get("login_browser", ""))),
        )
        attempt = cur.fetchone()
    if not attempt or not code:
        return failure
    client = os.environ["TELEGRAM_CLIENT_ID"]
    try:
        result = httpx.post(
            ISSUER + "/token",
            timeout=8,
            auth=(client, os.environ["TELEGRAM_CLIENT_SECRET"]),
            data=dict(
                grant_type="authorization_code",
                client_id=client,
                code=code,
                redirect_uri=callback_url(),
                code_verifier=attempt["verifier"],
            ),
        )
        result.raise_for_status()
        token = result.json()["id_token"]
        claims = jwt.decode(
            token,
            keys.get_signing_key_from_jwt(token).key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client,
            options={"require": ["exp", "iat", "sub", "id"]},
        )
        account = int(claims["id"])
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError):
        return failure
    with db() as cur:
        cur.execute(
            """SELECT m.* FROM memberships m JOIN users u ON u.id=m.user_id
            JOIN study_groups g ON g.id=m.group_id WHERE u.telegram_id=%s AND NOT g.is_demo ORDER BY g.id LIMIT 1""",
            (account,),
        )
        row = cur.fetchone()
        if not row:
            return RedirectResponse("/?login=membership", status_code=303)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("login_browser")
        session(cur, request, response, row["group_id"], row["user_id"])
        return response
