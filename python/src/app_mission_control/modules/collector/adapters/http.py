"""The sender: a snapshot to the app's ingest route over httpx2 (design section 4)."""

import httpx2

from app_mission_control.modules.collector.ports.outbound import (
    AppUnreachableError,
    SnapshotRejectedError,
)
from app_mission_control.modules.snapshots.ports.models import (
    Snapshot,
)
from app_mission_control.outbound.http import make_client

_BODY_SHOWN = 2000
_SERVER_ERROR = 500


class HttpSnapshotSender:
    """Implements ``SnapshotSender``: one PUT per snapshot, and every failure is loud."""

    def __init__(self, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._transport = transport  # tests pass httpx2.MockTransport

    async def send(self, app_url: str, snapshot: Snapshot) -> None:
        """PUT ``snapshot`` to ``<app_url>/api/snapshots/<source>``.

        Raises:
            SnapshotRejectedError: The app refused it (any answer but a 2xx or a 5xx).
            AppUnreachableError: The app did not answer, or answered a 5xx.
        """
        path = f"/api/snapshots/{snapshot.source}"
        async with make_client(app_url.rstrip("/"), transport=self._transport) as client:
            try:
                response = await client.put(
                    path,
                    content=snapshot.model_dump_json(),
                    headers={"Content-Type": "application/json"},
                )
            except httpx2.TransportError as error:
                msg = f"the app at {app_url} did not answer: {type(error).__name__}: {error}"
                raise AppUnreachableError(msg) from error
        if response.status_code >= _SERVER_ERROR:
            msg = f"the app at {app_url} failed: HTTP {response.status_code}"
            raise AppUnreachableError(msg)
        if not response.is_success:
            raise SnapshotRejectedError(
                snapshot.source, response.status_code, response.text[:_BODY_SHOWN]
            )
