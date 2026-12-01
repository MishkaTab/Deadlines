import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from .db import db, demo, telegram_membership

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


class Invitation(BaseModel):
    token: str


def valid_invitation(cur, invite_digest):
    cur.execute(
        """SELECT g.id AS group_id,g.name FROM group_invites i JOIN study_groups g ON g.id=i.group_id
           WHERE i.digest=%s AND i.expires_at>clock_timestamp() AND NOT g.is_demo FOR SHARE OF i""",
        (invite_digest,),
    )
    return cur.fetchone()


INVALID_INVITE = "Срок приглашения истёк или ссылка отозвана. Попросите у администратора новую ссылку."


@router.post("/invites/preview")
def preview_invite(invite: Invitation):
    if demo():
        raise HTTPException(404, "Приглашения доступны в рабочей версии.")
    with db() as cur:
        group = valid_invitation(cur, digest(invite.token))
        if not group:
            raise HTTPException(410, INVALID_INVITE)
        return {"group_name": group["name"]}


@router.post("/invites/start")
def join_login(invite: Invitation):
    return login_response(digest(invite.token))


@router.get("/auth/telegram")
def start_login():
    return login_response()


def login_response(invite_digest=None):
    if demo():
        raise HTTPException(404, "В демо выберите учебный профиль.")
    state, browser, verifier = [secrets.token_urlsafe(32) for _ in range(3)]
    with db() as cur:
        if invite_digest and not valid_invitation(cur, invite_digest):
            raise HTTPException(410, INVALID_INVITE)
        cur.execute("DELETE FROM login_attempts WHERE expires<=now()")
        cur.execute(
            "INSERT INTO login_attempts(state,browser_digest,verifier,invite_digest) VALUES(%s,%s,%s,%s)",
            (state, digest(browser), verifier, invite_digest),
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
    url = ISSUER + "/auth?" + query
    response = JSONResponse({"url": url}) if invite_digest else RedirectResponse(url)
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
            RETURNING verifier,invite_digest""",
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
        if attempt["invite_digest"]:
            group = valid_invitation(cur, attempt["invite_digest"])
            if not group:
                return RedirectResponse("/#join=", status_code=303)
            profile_name = str(
                claims.get("name") or claims.get("preferred_username") or ""
            ).strip()
            name = profile_name[:200] or f"Студент {account}"
            cur.execute(
                """INSERT INTO users(telegram_id,name) VALUES(%s,%s) ON CONFLICT(telegram_id)
                   DO UPDATE SET telegram_id=excluded.telegram_id RETURNING id""",
                (account, name),
            )
            user_id = cur.fetchone()["id"]
            cur.execute(
                """INSERT INTO memberships(group_id,user_id,role,last_invite_login) VALUES(%s,%s,'student',clock_timestamp())
                   ON CONFLICT(group_id,user_id) DO UPDATE SET last_invite_login=excluded.last_invite_login
                   RETURNING group_id,user_id""",
                (group["group_id"], user_id),
            )
            row = cur.fetchone()
        else:
            row = telegram_membership(cur, account)
        if not row:
            return RedirectResponse("/?login=membership", status_code=303)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("login_browser")
        session(cur, request, response, row["group_id"], row["user_id"])
        return response
