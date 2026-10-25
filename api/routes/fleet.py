import asyncio

from fastapi import APIRouter

router = APIRouter(tags=["fleet"])

FLEET_LABELS: dict[int, str] = {
    10700: "virtualization-mcp",
    10702: "git-github-mcp",
    10704: "advanced-memory-mcp",
    10706: "robotics-mcp",
    10708: "database-ops-mcp",
    10710: "unity3d-mcp",
    10714: "resonite-mcp",
    10718: "meta-mcp",
    10720: "calibre-mcp",
    10724: "mcp-studio",
    10728: "ring-mcp",
    10730: "moltbot-mcp",
    10738: "dark-app-factory",
    10740: "plex-mcp",
    10742: "filesystem-mcp",
    10746: "autohotkey-mcp",
    10748: "windows-operations-mcp",
    10750: "reversing-mcp",
    10756: "discord-mcp",
    10762: "winrar-mcp",
    10764: "openclaw-molt-mcp",
    10766: "osc-mcp",
    10768: "openmanus-mcp",
    10769: "openmanus-mcp-dashboard",
    10770: "arxiv-mcp",
    10772: "gimp-mcp",
    10774: "bumi-mcp",
    10776: "glance-mcp",
    10778: "xkcd-mcp",
    10780: "browser-mcp",
    10788: "pywinauto-mcp",
    10792: "avatar-mcp",
    10794: "documentation-mcp",
    10796: "reaper-mcp",
    10798: "multi-backup-mcp",
    10800: "alexa-mcp",
    10802: "bookmarks-mcp",
    10804: "rustdesk-mcp",
    10806: "docker-mcp",
    10808: "iflow-catalog-mcp",
    10810: "notion-mcp",
    10812: "email-mcp",
    10814: "notepadpp-mcp",
    10816: "toolbench-mcp",
    10818: "obs-mcp",
    10820: "tailscale-mcp",
    10822: "netatmo-mcp",
    10826: "directmedia-mcp",
    10828: "nest-protect-mcp",
    10830: "unity3d-mcp",
    10832: "local-llm-mcp",
    10834: "home-assistant-mcp",
    10836: "llm-txt-mcp",
    10838: "immich-mcp",
    10840: "beyondcompare-mcp",
    10842: "davinci-resolve-mcp",
    10844: "fastsearch-mcp",
    10848: "blender-mcp",
    10850: "monitoring-mcp",
    10852: "web-dev-mcp",
    10858: "ocr-mcp",
    10860: "system-admin-mcp",
    10862: "sakana-mcp",
    10864: "worldlabs-mcp",
    10870: "robofang",
    10874: "handbrake-mcp",
    10876: "virtualdj-mcp",
    10878: "vienna-live-mcp",
    10880: "vroidstudio-mcp",
    10882: "suno-mcp",
    10884: "songgeneration-mcp",
    10886: "myconf",
    10888: "myai",
    10892: "dreame-mcp / yahboom-mcp",
    10894: "dreame-mcp",
    10896: "publictransport-mcp",
    10898: "magentart-mcp",
    10900: "audiotool-nexus-mcp",
    10901: "observability-mcp",
    10922: "gtfs-mcp",
    10924: "kyutai-mcp",
    10927: "lewm-mcp",
    10928: "lewm-mcp-dashboard",
    10930: "songgeneration-studio",
    10932: "openclaude-mcp",
    10940: "alsergrund-bridge",
    10942: "ednaficator",
    10946: "aiwatcher-mcp",
    10948: "goose-mcp",
    10950: "opencode-cli-mcp (self)",
    10951: "opencode-cli-mcp-api (self)",
}

# Single source: the port list is derived from the labels dict. The old
# separate FLEET_PORTS list had drifted (labels existed for ports never
# probed, e.g. 10769/10808).
FLEET_PORTS = sorted(FLEET_LABELS)
REGISTRY_KNOWN: set[int] = set(FLEET_PORTS)


async def _probe(port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=0.5)
        writer.close()
        await writer.wait_closed()
        return True
    except Exception:
        return False


@router.get("/fleet")
async def list_fleet():
    results = await asyncio.gather(*[_probe(p) for p in FLEET_PORTS])
    apps = []
    for port, alive in zip(FLEET_PORTS, results):
        label = FLEET_LABELS.get(port, "unknown")
        apps.append(
            {
                "port": port,
                "alive": alive,
                "label": label,
                "name": label,
                "known": port in REGISTRY_KNOWN,
            }
        )
    return {"success": True, "data": {"apps": apps}}
