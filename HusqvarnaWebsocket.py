#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Husqvarna Automower Connect websocket client

Receives real-time events (battery, mower state/activity, planner, cutting height,
position, messages) from the Automower Connect API, so the plugin does not have to
poll the REST API every few minutes.

Same approach as the Home Assistant integration (aioautomower):
  * connect to wss://ws.openapi.husqvarna.dev/v1 with the REST access token
  * send an empty message every 60 seconds as keepalive
  * reconnect just before 2 hours, as Husqvarna closes the connection after 2 hours
  * reconnect with an increasing delay (max 10 minutes) after errors

Requires the python package 'websocket-client' (Debian: apt install python3-websocket).
When it is not installed, WEBSOCKET_AVAILABLE is False and the plugin keeps polling.
"""

import json
import threading
import time
from typing import Any, Callable, Dict, Optional

try:
    import websocket  # package: websocket-client
    WEBSOCKET_AVAILABLE = True
except ImportError:
    websocket = None
    WEBSOCKET_AVAILABLE = False

WS_URL = 'wss://ws.openapi.husqvarna.dev/v1'
KEEPALIVE_INTERVAL = 60       # seconds between empty keepalive messages
RECONNECT_AFTER = 7195        # seconds; Husqvarna closes the connection after 2 hours
RECV_TIMEOUT = 5              # seconds; also the max delay to notice a stop request
CONNECT_TIMEOUT = 10          # seconds
RECONNECT_DELAY_MIN = 2       # seconds
RECONNECT_DELAY_MAX = 600     # seconds
HEALTHY_AFTER = 60            # seconds connected before the reconnect delay is reset


class HusqvarnaWebsocket(threading.Thread):
    """Background thread that keeps a websocket connection with the Automower Connect API."""

    def __init__(
        self,
        get_auth_header: Callable[[], Optional[str]],
        on_event: Callable[[Dict[str, Any]], None],
        on_connection_change: Callable[[bool], None],
        log: Callable[[str], None],
    ) -> None:
        """
        Args:
            get_auth_header: returns the current 'Authorization' header value ('Bearer ...') or None
            on_event: called with each decoded event (dict with 'id', 'type' and 'attributes')
            on_connection_change: called with True/False when the connection state changes
            log: debug logging function
        """
        super().__init__(name='WebsocketThread', daemon=True)
        self._get_auth_header = get_auth_header
        self._on_event = on_event
        self._on_connection_change = on_connection_change
        self._log = log
        self._stop_event = threading.Event()
        self._ws = None
        self.connected = False
        self._healthy = False            # a message was received on the current connection

    def stop(self) -> None:
        """Request the thread to stop; the receive loop notices it within RECV_TIMEOUT seconds."""
        self._stop_event.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.shutdown()
            except Exception:
                pass

    def _set_connected(self, connected: bool) -> None:
        if connected != self.connected:
            self.connected = connected
            try:
                self._on_connection_change(connected)
            except Exception as err:
                self._log(f'Websocket: error in connection change callback: {err}')

    def run(self) -> None:
        delay = RECONNECT_DELAY_MIN
        while not self._stop_event.is_set():
            auth_header = self._get_auth_header()
            if not auth_header:
                # No token yet (login pending); wait and try again
                self._stop_event.wait(RECONNECT_DELAY_MIN * 5)
                continue

            connected_at = None
            try:
                self._log('Websocket: connecting.')
                self._ws = websocket.create_connection(
                    WS_URL,
                    header=[f'Authorization: {auth_header}'],
                    timeout=CONNECT_TIMEOUT,
                )
                self._ws.settimeout(RECV_TIMEOUT)
                self._set_connected(True)
                self._log('Websocket: connected.')
                self._healthy = False
                connected_at = time.monotonic()
                self._receive_loop()
                delay = RECONNECT_DELAY_MIN
            except Exception as err:
                self._log(f'Websocket: connection error: {err}')
                self._set_connected(False)
                # Back to the short delay only when the last connection really worked (a message
                # received or a minute connected). Otherwise a connection that Husqvarna closes
                # straight away (eg expired token) would be retried every 2 seconds.
                if connected_at is not None and (self._healthy or time.monotonic() - connected_at > HEALTHY_AFTER):
                    delay = RECONNECT_DELAY_MIN
                if self._stop_event.wait(delay):
                    break
                delay = min(delay * 2, RECONNECT_DELAY_MAX)
            finally:
                self._close()

        self._set_connected(False)
        self._log('Websocket: thread stopped.')

    def _receive_loop(self) -> None:
        """Receive messages until stop, scheduled reconnect or error (raised to run())."""
        connected_at = last_keepalive = time.monotonic()
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - connected_at > RECONNECT_AFTER:
                # Scheduled reconnect: keep 'connected' state, run() reconnects immediately
                self._log('Websocket: scheduled reconnect.')
                return
            if now - last_keepalive > KEEPALIVE_INTERVAL:
                self._ws.send('')
                last_keepalive = now

            try:
                message = self._ws.recv()
            except websocket.WebSocketTimeoutException:
                continue

            if self._stop_event.is_set():
                return
            if not message:
                if not self._ws.connected:
                    raise ConnectionError('connection closed by Husqvarna')
                self._healthy = True
                # Empty message = answer on keepalive
                continue
            self._healthy = True
            try:
                event = json.loads(message)
            except (TypeError, ValueError):
                self._log(f'Websocket: unable to decode message: {message!r}')
                continue
            if isinstance(event, dict) and event.get('type'):
                self._on_event(event)

    def _close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close(timeout=1)
            except Exception:
                pass
