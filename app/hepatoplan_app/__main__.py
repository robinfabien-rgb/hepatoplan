"""Lance l'application HepatoPlan : serveur local + fenêtre native (ou navigateur)."""
import argparse
import socket
import threading
import time
import webbrowser


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    ap = argparse.ArgumentParser(description="HepatoPlan")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--browser", action="store_true", help="ouvrir dans le navigateur au lieu d'une fenêtre")
    ap.add_argument("--no-window", action="store_true", help="serveur seul (développement)")
    a = ap.parse_args()

    import uvicorn

    from hepatoplan_app.server import app

    port = a.port or free_port()
    url = f"http://127.0.0.1:{port}/"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    while not server.started:
        time.sleep(0.05)
    print(f"HepatoPlan : {url}")
    from hepatoplan_app import server as srv

    srv.STATE["base_url"] = url.rstrip("/")

    if a.no_window:
        th.join()
        return
    if not a.browser:
        try:
            import webview

            webview.create_window("HepatoPlan", url, width=1500, height=950, min_size=(1100, 700),
                                  background_color="#0a0f1a")
            webview.start()
            server.should_exit = True
            return
        except Exception as e:  # pas de moteur web natif : on bascule sur le navigateur
            print(f"Fenêtre native indisponible ({e}) — ouverture dans le navigateur.")
    webbrowser.open(url)
    try:
        th.join()
    except KeyboardInterrupt:
        server.should_exit = True


if __name__ == "__main__":
    main()
