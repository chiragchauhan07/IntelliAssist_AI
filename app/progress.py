import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

import anyio
from fastapi.responses import StreamingResponse


class IngestionError(ValueError):
    """Safe to show to the uploader."""


_sink = ContextVar("sink", default=lambda name, data: None)
_file = ContextVar("file", default={})


def select_file(index: int, filename: str) -> None:
    _file.set(dict(index=index, filename=filename))


@contextmanager
def step(name: str, label: str, **details: object) -> Iterator[dict]:
    started = perf_counter()

    def send(state: str) -> None:
        _sink.get()(
            "upload" if _file.get() else "step",
            {
                **_file.get(),
                "step": name,
                "label": label,
                "state": state,
                "details": dict(details),
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )

    send("active")
    try:
        yield details
    except Exception as exc:
        details["reason"] = (
            str(exc)
            if isinstance(exc, IngestionError)
            else f"{label} failed. Please retry."
        )
        send("error")
        raise
    else:
        send("done")


def stream_events(work: Callable) -> StreamingResponse:
    async def events():
        sender, receiver = anyio.create_memory_object_stream(32)

        def run():
            def emit(name: str, data: dict) -> None:
                frame = f"event: {name}\ndata: {json.dumps(data)}\n\n"
                anyio.from_thread.run(sender.send, frame)

            _sink.set(emit)
            try:
                work(emit)
            except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                pass
            finally:
                anyio.from_thread.run_sync(sender.close)

        async with anyio.create_task_group() as group:
            group.start_soon(anyio.to_thread.run_sync, run)
            async with receiver:
                async for frame in receiver:
                    yield frame

    return StreamingResponse(events(), media_type="text/event-stream")
