"""The built web app, served from the app's own origin (design section 2, D7).

The local run's image holds ``web/dist`` and names it in ``APP_MISSION_CONTROL_WEB_DIR``: the
browser then reaches the page and the API through one origin, so no CORS header is ever needed.
The routes sit behind the request guard like every other, and are added last, so they answer only
what no API route does.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

INDEX = "index.html"
REVALIDATE = {"Cache-Control": "no-cache"}
"""The page is revalidated on every load, so a rebuilt image shows at once; what it links is
named by content hash (``assets/index-<hash>.js``) and needs no such header."""


def serve_web_app(app: FastAPI, directory: Path) -> None:
    """Serve the files of ``directory`` from ``/``, and its ``index.html`` at ``/`` itself.

    The files are listed once, now: a request is looked up in that list and never joined to a
    path, so nothing outside the directory can be asked for. A symbolic link is not a file of the
    directory, whether it names a file or a directory on the way to one: it is left out of the
    list, so a link in a build never serves what it points at. The web app routes in the URL's
    hash (``web/src/modules/workstreams/ui/route.ts``), so no other path needs the page.

    Raises:
        ValueError: The directory holds no ``index.html``: a wrong setting fails startup, it does
            not serve an empty site.
    """
    root = directory.resolve()
    files = {
        file.relative_to(root).as_posix(): file
        for file in sorted(root.rglob("*"))
        # resolve() follows every link on the way: a path it changes goes through one.
        if file.is_file() and file.resolve() == file
    }
    if INDEX not in files:
        msg = f"APP_MISSION_CONTROL_WEB_DIR: no {INDEX} in {directory} (run `make web-build`)"
        raise ValueError(msg)

    @app.get("/{path:path}", include_in_schema=False)
    def web_file(path: str) -> FileResponse:
        name = path or INDEX
        file = files.get(name)
        if file is None:
            raise HTTPException(status_code=404)
        return FileResponse(file, headers=REVALIDATE if name == INDEX else None)
