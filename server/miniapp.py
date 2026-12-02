"""Verify Telegram's Ed25519 Mini App launch signature for this bot."""

import base64
import hashlib
import json
import os
import time
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException

# Production key published at https://core.telegram.org/bots/webapps#validating-data-for-third-party-use
TELEGRAM_KEY = Ed25519PublicKey.from_public_bytes(
    bytes.fromhex("e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d")
)
LAUNCH_TTL = 600


def verified_launch(raw):
    try:
        pairs = parse_qsl(
            raw,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=40,
            errors="strict",
        )
        fields = dict(pairs)
        if len(pairs) != len(fields) or any(
            not k.isidentifier() or "\n" in v or "\r" in v for k, v in pairs
        ):
            raise ValueError()
        encoded = fields.pop("signature")
        signature = base64.b64decode(
            encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
        )
        fields.pop("hash", None)
        bot_id = os.environ["TELEGRAM_BOT_TOKEN"].partition(":")[0]
        check = "\n".join(
            [f"{bot_id}:WebAppData", *(f"{k}={fields[k]}" for k in sorted(fields))]
        )
        TELEGRAM_KEY.verify(signature, check.encode())
        issued = int(fields["auth_date"])
        if not -30 <= time.time() - issued < LAUNCH_TTL:
            raise HTTPException(
                401,
                "Время входа истекло. Откройте кабинет заново из личного чата с ботом.",
            )
        user = json.loads(fields["user"])
        if (
            not isinstance(user, dict)
            or type(user.get("id")) is not int
            or not 0 < user["id"] < 2**52
            or user.get("is_bot")
        ):
            raise ValueError()
        name = " ".join(
            str(user[k]) for k in ("first_name", "last_name") if user.get(k)
        ).strip()[:200]
        return (
            user["id"],
            name or f"Пользователь {user['id']}",
            hashlib.sha256(signature).hexdigest(),
            issued,
        )
    except (InvalidSignature, ValueError, TypeError, KeyError, UnicodeError):
        raise HTTPException(
            401,
            "Telegram не подтвердил открытие кабинета. Отправьте боту /start и нажмите новую кнопку «Открыть кабинет».",
        ) from None
