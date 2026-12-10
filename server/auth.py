import base64
import hashlib
import logging
import os
import re
import secrets
from urllib.parse import quote, urlencode

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .chats import bot_link, refresh_subscriptions
from .db import db, demo, registered_user, telegram_membership

from .miniapp import LAUNCH_TTL, verified_launch
from .login_codes import redeem_code

router = APIRouter()
log = logging.getLogger(__name__)
ISSUER = "https://oauth.telegram.org"
keys = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=8)


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def session(cur, request, response, group, user, *, embedded=False):
    cookie_name = "tg_sid" if embedded else "sid"
    token = secrets.token_urlsafe(32)
    cur.execute(
        "DELETE FROM sessions WHERE digest=%s OR expires<=now()",
        (digest(request.cookies.get(cookie_name, "")),),
    )
    cur.execute(
        "INSERT INTO sessions(digest,group_id,user_id) VALUES(%s,%s,%s)",
        (digest(token), group, user),
    )
    response.set_cookie(
        cookie_name,
        token,
        httponly=True,
        secure=not demo(),
        samesite="none" if embedded else "lax",
        max_age=14 * 86400,
    )
    if embedded:
        partition_cookie(response)


def partition_cookie(response):
    # Python 3.13 cannot express Partitioned using set_cookie.
    key, value = response.raw_headers[-1]
    assert key == b"set-cookie"
    response.raw_headers[-1] = (key, value + b"; Partitioned")


def member(cur, request, reviewer=False, *, refresh=True):
    cur.execute(
        """SELECT u.id AS user_id,u.name,u.telegram_id,g.id AS group_id,
           coalesce(g.name,'Личный кабинет') AS group_name,coalesce(g.timezone,'Europe/Moscow') AS timezone
           FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN study_groups g ON g.id=s.group_id
           WHERE s.digest=%s AND s.expires>now() AND (u.telegram_id IS NULL)=%s
           AND (s.group_id IS NULL OR g.is_demo=%s)""",
        (
            digest(request.cookies.get("tg_sid") or request.cookies.get("sid", "")),
            demo(),
            demo(),
        ),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(401, "Войдите через Telegram, чтобы открыть кабинет.")
    account = row.pop("telegram_id")
    if account and refresh:
        refresh_subscriptions(cur, row["user_id"], account)
    cur.execute(
        """SELECT EXISTS(SELECT 1 FROM source_access WHERE user_id=%s AND can_review)
           AS allowed""",
        (row["user_id"],),
    )
    row["role"] = "reviewer" if cur.fetchone()["allowed"] else "student"
    if reviewer and row["role"] != "reviewer":
        raise HTTPException(
            403, "Проверка доступна администраторам подключённых чатов."
        )
    return row


def demo_only():
    if not demo():
        raise HTTPException(404, "Страница не найдена.")


@router.get("/config")
def config():
    return {"demo": demo()}


@router.get("/bot/open")
def open_bot(action: str = "add"):
    if demo() or action not in {"add", "admin", "start", "login"}:
        raise HTTPException(404, "Страница не найдена.")
    return RedirectResponse(bot_link(action))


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
            "DELETE FROM sessions WHERE digest IN (%s,%s)",
            (
                digest(request.cookies.get("sid", "")),
                digest(request.cookies.get("tg_sid", "")),
            ),
        )
    response.delete_cookie("sid")
    if "tg_sid" in request.cookies:
        response.delete_cookie("tg_sid", secure=True, httponly=True, samesite="none")
        partition_cookie(response)
    return {"ok": True}


class MiniAppLaunch(BaseModel):
    embedded: bool = False
    init_data: str = Field(min_length=1, max_length=16384)


class BotLogin(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    embedded: bool = False


@router.post("/auth/bot-code")
def bot_code_login(body: BotLogin, request: Request, response: Response):
    if demo():
        raise HTTPException(404, "В демо выберите учебный профиль.")
    with db() as cur:
        identity = redeem_code(cur, body.code)
        if identity:
            account = identity["telegram_id"]
            user = registered_user(cur, account, identity["display_name"])
            group = telegram_membership(cur, account)
            session(
                cur,
                request,
                response,
                group["group_id"] if group else None,
                user,
                embedded=body.embedded or "tg_sid" in request.cookies,
            )
            return {"ok": True}
    # Wrong attempts must commit before FastAPI handles the error.
    raise HTTPException(
        401, "Код не подошёл. Проверьте его или запросите новый у бота командой /login."
    )


@router.post("/auth/miniapp/preview")
def miniapp_preview(launch: MiniAppLaunch):
    if demo():
        raise HTTPException(404, "Страница не найдена.")
    _, name, _, _ = verified_launch(launch.init_data)
    return {"name": name}


@router.post("/auth/miniapp")
def miniapp_login(launch: MiniAppLaunch, request: Request, response: Response):
    if demo():
        raise HTTPException(404, "Страница не найдена.")
    account, name, launch_digest, issued = verified_launch(launch.init_data)
    with db() as cur:
        cur.execute("DELETE FROM miniapp_logins WHERE expires<=now()")
        cur.execute(
            """INSERT INTO miniapp_logins(digest,expires) VALUES(%s,to_timestamp(%s))
                       ON CONFLICT DO NOTHING RETURNING digest""",
            (launch_digest, issued + LAUNCH_TTL),
        )
        if not cur.fetchone():
            raise HTTPException(
                409,
                "Этот вход уже подтверждён. Откройте кабинет заново из чата с ботом.",
            )
        user = registered_user(cur, account, name)
        group = telegram_membership(cur, account)
        session(
            cur,
            request,
            response,
            group["group_id"] if group else None,
            user,
            embedded=launch.embedded,
        )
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
        ),
        quote_via=quote,
    )
    url = ISSUER + "/auth?" + query
    response = JSONResponse({"url": url}) if invite_digest else RedirectResponse(url)
    response.set_cookie(
        f"login_{state}",
        browser,
        path="/api/auth/callback",
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


def callback_url():
    return os.environ["PUBLIC_ORIGIN"].rstrip("/") + "/api/auth/callback"


@router.get("/auth/callback")
def finish_login(request: Request, state: str = "", code: str = "", error: str = ""):
    if demo():
        raise HTTPException(404, "Страница не найдена.")

    def failure(reason):
        log.warning("Telegram sign-in stopped: %s", reason)
        return RedirectResponse("/?login=" + reason, status_code=303)

    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", state):
        return failure("restart")
    cookie_name = f"login_{state}"
    browser = request.cookies.get(cookie_name) or request.cookies.get("login_browser")
    if not browser:
        return failure("browser")

    with db() as cur:
        cur.execute(
            """DELETE FROM login_attempts WHERE state=%s AND browser_digest=%s AND expires>now()
            RETURNING verifier,invite_digest""",
            (state, digest(browser)),
        )
        attempt = cur.fetchone()
    if not attempt:
        return failure("restart")
    if error or not code:
        return failure("cancelled" if error == "access_denied" else "provider")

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
        payload = result.json()
        if isinstance(payload, dict) and payload.get("error"):
            provider_error = payload["error"]
            return failure(
                {
                    "invalid_client": "configuration",
                    "invalid_grant": "restart",
                    "access_denied": "cancelled",
                }.get(provider_error, "provider")
            )
        result.raise_for_status()
        token = payload["id_token"]
        claims = jwt.decode(
            token,
            keys.get_signing_key_from_jwt(token).key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client,
            options={"require": ["exp", "iat", "sub", "id"]},
        )
        account = int(claims["id"])
    except (httpx.RequestError, jwt.PyJWKClientConnectionError):
        return failure("network")
    except httpx.HTTPStatusError:
        return failure("provider")
    except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
        log.warning("Telegram identity validation error: %s", type(exc).__name__)
        return failure("identity")
    with db() as cur:
        if attempt["invite_digest"]:
            group = valid_invitation(cur, attempt["invite_digest"])
            if not group:
                return RedirectResponse("/#join=", status_code=303)
        profile_name = str(claims.get("name") or claims.get("preferred_username") or "")
        user_id = registered_user(cur, account, profile_name)
        if attempt["invite_digest"]:
            cur.execute(
                """INSERT INTO memberships(group_id,user_id,role,last_invite_login) VALUES(%s,%s,'student',clock_timestamp())
                   ON CONFLICT(group_id,user_id) DO UPDATE SET last_invite_login=excluded.last_invite_login
                   RETURNING group_id,user_id""",
                (group["group_id"], user_id),
            )
            row = cur.fetchone()
        else:
            row = telegram_membership(cur, account)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(cookie_name, path="/api/auth/callback")
        if "login_browser" in request.cookies:
            response.delete_cookie("login_browser")
        session(cur, request, response, row["group_id"] if row else None, user_id)
        return response
