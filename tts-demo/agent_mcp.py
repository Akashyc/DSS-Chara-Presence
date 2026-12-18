"""Keep existing stdio host configurations working."""
from pathlib import Path
from runpy import run_path

if __name__ == "__main__":
    entry = Path(__file__).resolve().parents[1] / "modules" / "voice" / "mcp" / "agent_mcp.py"
    run_path(str(entry), run_name="__main__")
