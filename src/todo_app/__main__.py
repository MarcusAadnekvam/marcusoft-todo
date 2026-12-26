import argparse
import os

import uvicorn

from .auth import Auth
from .main import create_app


def main():
    parser = argparse.ArgumentParser(prog="todo_app")
    parser.add_argument("--local", action="store_true", help="no login, this machine only")
    parser.add_argument("--db", default=os.environ.get("TODO_DB", "data/todo.db"))
    parser.add_argument("--host", default=os.environ.get("TODO_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TODO_PORT", "8765")))
    args = parser.parse_args()
    try:
        auth = Auth("local") if args.local else Auth(
            os.environ.get("TODO_AUTH", "cloudflare"),
            os.environ.get("TODO_ALLOWED_USER", ""),
            team=os.environ.get("TODO_CF_TEAM", ""),
            audience=os.environ.get("TODO_CF_AUD", ""),
        )
    except ValueError as problem:
        parser.error(str(problem))
    uvicorn.run(create_app(args.db, auth), host=args.host, port=args.port, server_header=False)


if __name__ == "__main__":
    main()
