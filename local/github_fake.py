"""An invented GitHub for the end-to-end test of the collector service (local/e2e.py).

It runs in the test's Compose project alone (the `github-fake` service of compose.e2e.yaml), on
the collector's network, and answers the three requests the collector makes as GitHub's API
would for a fine-grained token: `GET /rate_limit`, `POST /graphql` and `GET /repos/...`. Which
tokens it accepts, and whose each is, the test tells it (`POST /_control`); every request it
was sent is listed back by the name the test gave the token, never the token (`GET /_seen`).
Every owner, repo and token here is invented. Standard library only.

A token reaches one owner, as a fine-grained token does: a query about another owner is
answered with a GraphQL error of type FORBIDDEN and no data.
"""

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPOS = ("rocket", "launchpad")
LOCK = threading.Lock()
VALID: dict[str, dict[str, str]] = {}  # token -> {"owner": ..., "name": ...}
SEEN: list[dict[str, object]] = []


def repo(owner: str, name: str) -> dict[str, object]:
    """A repo with nothing open and nothing recent: the collector lists it and reads no detail."""
    return {
        "nameWithOwner": f"{owner}/{name}",
        "url": f"https://github.com/{owner}/{name}",
        "isPrivate": False,
        "pushedAt": "2020-01-01T00:00:00Z",
        "defaultBranchRef": {"name": "main"},
        "openIssues": {"totalCount": 0},
        "openPulls": {"totalCount": 0},
        "milestones": {"totalCount": 0},
        "latestIssue": {"nodes": []},
        "latestPull": {"nodes": []},
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:  # nothing of a request is logged
        del args

    def answer(self, status: int, document: object, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(document).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> dict[str, object]:
        length = int(self.headers.get("Content-Length") or 0)
        document = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(document, dict):
            raise TypeError("not a JSON object")
        return document

    def holder(self, asked: str) -> dict[str, str] | None:
        """Whose token the request carries, noted with what it asked; None when it is refused."""
        sent = self.headers.get("Authorization", "")
        with LOCK:
            holder = VALID.get(sent.removeprefix("Bearer ")) if sent.startswith("Bearer ") else None
            SEEN.append(
                {
                    "path": self.path,
                    "asked": asked,
                    "token": holder["name"] if holder else None,
                    "token_owner": holder["owner"] if holder else None,
                }
            )
        if holder is None:
            self.answer(401, {"message": "Bad credentials"})
        return holder

    def do_GET(self) -> None:
        if self.path == "/_seen":
            with LOCK:
                self.answer(200, {"requests": list(SEEN)})
            return
        holder = self.holder("")
        if holder is None:
            return
        if self.path == "/rate_limit":
            budget = {"limit": 5000, "remaining": 4900, "reset": int(time.time()) + 3600}
            self.answer(
                200,
                {"resources": {"graphql": budget}},
                {"github-authentication-token-expiration": "2030-01-01 00:00:00 UTC"},
            )
            return
        self.answer(404, {"message": "Not Found"})

    def do_POST(self) -> None:
        if self.path == "/_control":
            valid = self.body()["valid"]
            with LOCK:
                VALID.clear()
                VALID.update(valid)  # type: ignore[arg-type]
                SEEN.clear()
            self.answer(200, {"valid": len(VALID)})
            return
        if self.path != "/graphql":
            self.answer(404, {"message": "Not Found"})
            return
        asked = self.body()
        variables = asked.get("variables")
        owner = str(variables.get("owner", "")) if isinstance(variables, dict) else ""
        holder = self.holder(owner)
        if holder is None:
            return
        spent = {"cost": 1, "remaining": 4900}
        if holder["owner"] != owner.lower():
            self.answer(
                200,
                {
                    "data": {"rateLimit": spent, "repositoryOwner": None},
                    "errors": [
                        {
                            "type": "FORBIDDEN",
                            "message": "Resource not accessible by personal access token",
                        }
                    ],
                },
            )
            return
        if "query OwnerRepos" in str(asked.get("query")):
            nodes = [repo(owner, name) for name in REPOS]
            listing = {
                "totalCount": len(nodes),
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": nodes,
            }
            self.answer(
                200, {"data": {"rateLimit": spent, "repositoryOwner": {"repositories": listing}}}
            )
            return
        self.answer(200, {"data": {"rateLimit": spent, "repository": None}})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), Handler).serve_forever()
