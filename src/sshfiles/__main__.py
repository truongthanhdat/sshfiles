import argparse
import secrets

from .app import REQUEST_LIMIT, create_app
from .filesystem import RootFolder


def main():
    parser = argparse.ArgumentParser(description="Browse a folder over an SSH tunnel.")
    parser.add_argument("root", help="folder to serve")
    parser.add_argument("--port", type=int, default=8765, help="loopback port (default: 8765)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    try:
        root = RootFolder(args.root)
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"sshfiles: could not open the root folder: {exc}\n")

    with root:
        from waitress import serve

        token = secrets.token_urlsafe(32)
        app = create_app(root, token)
        print(f"Open http://127.0.0.1:{args.port} through your SSH tunnel.", flush=True)
        print(f"Sign-in token: {token}", flush=True)
        try:
            serve(app, host="127.0.0.1", port=args.port, max_request_body_size=REQUEST_LIMIT)
        except OSError as exc:
            parser.exit(1, f"sshfiles: could not serve the folder: {exc}\n")
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
