"""CLI registration for verified initial curation transport preparation."""

import json
from pathlib import Path
from typing import Annotated

import typer

from .curation_transport_continuation import prepare_transport_continuation


def prepare_curation_transport(
    output: Annotated[Path, typer.Option(file_okay=False, help="Working/output directory")],
    original_binding: Annotated[str, typer.Option()],
    native_queue: Annotated[Path, typer.Option(exists=True, file_okay=False)],
    native_job: Annotated[str, typer.Option()],
) -> None:
    """Prepare one verified pre-inference failure for ordinary guarded curation review."""
    result = prepare_transport_continuation(output, original_binding, native_queue, native_job)
    typer.echo(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "binding_sha256",
                    "original_iteration_continued",
                    "additional_editor_corrections",
                    "publication_approved",
                )
            }
        )
    )


def register_transport_command(app: typer.Typer) -> None:
    """Keep this preparation surface separate from model execution."""
    app.command("prepare-curation-transport")(prepare_curation_transport)
