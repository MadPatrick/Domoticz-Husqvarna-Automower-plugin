# Tests

Offline tests: the plugin runs against a fake of the Domoticz Extended plugin framework
(`fakes/DomoticzEx.py`), an httpx MockTransport that imitates the Automower Connect API
(`fake_api.py`) and a local websocket server (`ws_server.py`). No Husqvarna account,
Domoticz or network is needed.

    pip3 install httpx websocket-client websockets
    python3 -m unittest discover -s tests -v

Without `websockets`/`websocket-client` the websocket tests are skipped.
GitHub Actions runs the same command on every push and pull request.
