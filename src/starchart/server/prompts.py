"""Ready-made requests that tell the agent which tools to use, in what order."""
from __future__ import annotations


def register(mcp) -> None:
    @mcp.prompt()
    def review_change(source: str = "") -> str:
        """Review the current change for what it can break."""
        where = f' for source "{source}"' if source else ""
        return (f"Review my current change{where}. Run `git diff`, pass its output to change_impact "
                "(use indexed=\"after\" if the index was built after the change; check with "
                "changed_files). Run risk_score on the riskiest changed functions, and read_code "
                "where you need the body of a caller. Report: what changed, who is affected, which "
                "endpoints and tests are involved, what lacks a test, and what you could not trace.")

    @mcp.prompt()
    def trace_endpoint(endpoint: str, source: str = "") -> str:
        """Follow one HTTP endpoint through the code."""
        where = f' in source "{source}"' if source else ""
        return (f"Trace the endpoint {endpoint}{where}. Find its handler with list_endpoints, follow it "
                "with calls_from, and read_code the important steps. Explain the flow in order, with "
                "file and line, and say where the trail stops (unresolved calls, `likely` links).")

    @mcp.prompt()
    def map_dependencies(symbol: str, source: str = "") -> str:
        """Show what a function depends on and what depends on it."""
        where = f' in source "{source}"' if source else ""
        return (f"Map the dependencies of `{symbol}`{where}. Use explain_symbol, then who_calls and "
                "calls_from, and find_path to show how it is reached from an entry point. Mark links "
                "that are only `likely`.")

    @mcp.prompt()
    def summarize_source(source: str) -> str:
        """Introduce a codebase to someone new."""
        return (f'Introduce source "{source}" to a new developer. Start with summarize, then hotspots '
                "and cycles, and use find_code with kind=\"doc\" for its purpose and setup. Cover what "
                "it does, how it is laid out, the entry points, and what to be careful changing.")
