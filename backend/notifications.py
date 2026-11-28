"""Reads Windows 11 toast notifications and hands new ones to a callback.

Uses the WinRT UserNotificationListener API. Polls every 2 s (the push event
needs a packaged app, polling works from plain Python).
User must allow access: Settings > Privacy & security > Notifications.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from typing import Awaitable, Callable

log = logging.getLogger("notif")
Cb = Callable[[str, str, str], Awaitable[None]]  # (app, title, body)

APP_ICON_GUESS = {"whatsapp": "whatsapp", "telegram": "telegram", "discord": "discord",
                  "outlook": "outlook", "mail": "gmail", "gmail": "gmail",
                  "messenger": "messenger", "instagram": "instagram", "facebook": "facebook"}


def icon_for(app_name: str) -> str:
    low = app_name.lower()
    for key, icon in APP_ICON_GUESS.items():
        if key in low:
            return icon
    return "unknown"


async def run(callback: Cb, poll: float = 2.0) -> None:
    if sys.platform != "win32":
        log.warning("Notification forwarding only works on Windows")
        return
    try:
        from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
        from winrt.windows.ui.notifications.management import (UserNotificationListener,
                                                               UserNotificationListenerAccessStatus)
    except ImportError:
        log.error("winrt packages missing - run: pip install -r requirements.txt")
        return

    listener = UserNotificationListener.current
    status = await listener.request_access_async()
    if status != UserNotificationListenerAccessStatus.ALLOWED:
        log.error("Notification access denied. Turn it on in Windows Settings > Privacy > Notifications")
        return

    seen: set[int] = set()
    first = True
    while True:
        try:
            items = await listener.get_notifications_async(NotificationKinds.TOAST)
            for n in items:
                if n.id in seen:
                    continue
                seen.add(n.id)
                if first:
                    continue  # skip notifications already sitting in Action Center at startup
                try:
                    app = n.app_info.display_info.display_name
                except Exception:
                    app = "App"
                binding = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                if binding is None:
                    continue
                texts = [t.text for t in binding.get_text_elements()]
                title = texts[0] if texts else app
                body = " ".join(texts[1:]) if len(texts) > 1 else ""
                await callback(app, title, body)
            first = False
            if len(seen) > 2000:
                seen = {n.id for n in items}
        except Exception as e:  # keep polling even if one read fails
            log.debug("poll error: %s", e)
        await asyncio.sleep(poll)
