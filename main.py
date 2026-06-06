import typer
from typing import Optional
from commands import remote, local

app = typer.Typer()

# Remote commands
app.command(name="fetch")(remote.fetch)
app.command(name="search")(remote.search)
app.command(name="tag")(remote.tag)

@app.command(name="lookup")
def lookup_wrapper(
    id: Optional[int] = typer.Option(None, "--id", help="Lookup modidstrs for this modid"),
    name: Optional[str] = typer.Option(None, "--name", help="Lookup modid for this modidstr")
):
    remote.lookup(id, name)

# Local commands
app.command(name="scan")(local.scan)
app.command(name="list-active")(local.list_active)
app.command(name="stats")(local.stats)
app.command(name="upgrade-readiness")(local.upgrade_readiness)

if __name__ == "__main__":
    app()
