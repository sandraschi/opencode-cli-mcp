import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter(tags=["opencode-tools"])

_REPO = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = _REPO / ".opencode" / "tools"
PLUGIN_FILE = _REPO / ".opencode" / "plugins" / "opencode-cli-mcp-tools.ts"
INSTALL_PATH = ".opencode/plugins/opencode-cli-mcp-tools.ts"

# OpenCode 2.4.5 registers every tool in one plugin file.
_TOOL_BLOCK = re.compile(
    r'tools\.add\(\{\s*name:\s*"([^"]+)",\s*description:\s*"([^"]+)"',
    re.S,
)

_CATEGORY = (
    ("fleet_", "Fleet"),
    ("sessions_", "Sessions"),
    ("runs_", "Runs"),
    ("providers", "System"),
    ("system", "System"),
    ("tools", "Meta"),
)


def _category(name: str) -> str:
    for prefix, category in _CATEGORY:
        if name.startswith(prefix):
            return category
    return "Other"


def _label(name: str) -> str:
    return name.replace("_", " ").title()


def _scan_tools() -> list[dict]:
    if PLUGIN_FILE.is_file():
        try:
            source = PLUGIN_FILE.read_text(encoding="utf-8")
        except OSError:
            source = ""
        items = []
        for name, description in _TOOL_BLOCK.findall(source):
            items.append(
                {
                    "name": name,
                    "label": _label(name),
                    "category": _category(name),
                    "description": description,
                    "source": source,
                }
            )
        if items:
            return items
    items = []
    if not TOOLS_DIR.is_dir():
        return items
    for f in sorted(TOOLS_DIR.iterdir()):
        if f.suffix != ".ts":
            continue
        try:
            source = f.read_text(encoding="utf-8")
        except OSError:
            continue
        items.append(
            {
                "name": f.stem,
                "label": _label(f.stem),
                "category": _category(f.stem),
                "description": "",
                "source": source,
            }
        )
    return items


def _tool_or_404(name: str) -> dict:
    for tool in _scan_tools():
        if tool["name"] == name:
            return tool
    raise HTTPException(status_code=404, detail=f"Tool '{name}' not found")


@router.get("/opencode-tools")
async def list_opencode_tools():
    tools = _scan_tools()
    return {"success": True, "data": {"tools": tools, "install_path": INSTALL_PATH}}


@router.get("/opencode-tools/{name}")
async def get_opencode_tool(name: str):
    return {"success": True, "data": _tool_or_404(name)}
