"""The Display tab's codec list: a row per video codec, in the order offered.

The same model as freerdp-web's Video list (web/options.js), so both clients
offer the same choices with the same words. A row is ticked or not, has a
Colour (4:4:4 or 4:2:0) where the codec has both, and HEVC a Bit depth
(Automatic, 10-bit, 8-bit); AV1 and AV2 show 8-bit until the client decodes
their 10-bit form.

The client offers the ticked codecs in the list's order, and the server picks
the first it can send: the kit's servers honour the client's order (FreeRDP
server/shadow/shadow_caps_order.c); a Windows server picks its own best. The
PO, 2026-12-01 (decision B): a row's state is "offered" or "off", nothing
more, so "HEVC, then AV1" keeps AV1 as the fallback of a server without HEVC.
Planar, ClearCodec and uncompressed bitmaps are part of every capability set:
always there, never in the list.

The setting stays the /gfx value it always was ("(default)", "off", or what
follows /gfx:), so what earlier versions saved opens as rows: parse() reads
it the way FreeRDP's command line does. A /gfx list offers exactly the codecs
it names, in its order, AV1 and AV2 included (FreeRDP release-20261120.2,
c22c1c2c4; every client this window connects with is newer: the
+gfx-codec-strict check), so nothing is named ":off". The rows themselves, the
unticked ones too, are kept beside it in their own setting (gfx_order, order_value()): the
/gfx value holds only what is sent, so it has no place for an unticked row, and
read alone it put those at the end, ticked ones bunched on top (the owner,
2026-12-12: "the encoding chosen should not move up"). Ticking a row never moves
it; only its arrows do. settle() takes the rows from gfx_order while the two
agree, else from the /gfx value (an older version saved or changed it). No
row ticked is NONE_SETTING, never sent: FreeRDP has no "no codec" list (an
empty /gfx: is an error, -gfx drops the whole graphics pipeline).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

# id -> (rank: how the server chooses, best first; has a Colour; Bit depth: True, "later" or None)
VIDEO = {
    "av2": (6, True, "later"),
    "av1": (5, True, "later"),
    "hevc": (4, True, True),
    "h264": (3, True, None),
    "progressive": (2, False, None),
    "rfx": (1, False, None),
}
NAMES = {"av2": "AV2", "av1": "AV1", "hevc": "HEVC", "h264": "H.264",
         "progressive": "RemoteFX progressive", "rfx": "RemoteFX"}
BITS = ("auto", "10", "8")
DEFAULT_SETTING = "(default)"  # the client's own choice: nothing passed
OFF_SETTING = "off"            # no graphics pipeline: -gfx
# a list with no row ticked: FreeRDP has no "no codec" list, so it is never sent; the Display
# tab says so and Connect waits for a tick (the PO's must, 2026-12-12: "never silent")
NONE_SETTING = "none"


@dataclass(frozen=True)
class Row:
    id: str
    on: bool = True
    i444: bool = True
    bits: str = "auto"  # HEVC only: "auto" names none, else :10 or :8


def default_rows() -> list[Row]:
    """The client's own order when no codec is named (FreeRDP client/common/gfx_default_order.c:
    HEVC 4:2:0, AV1, AV2, then H.264, RemoteFX, progressive): what "Default order" puts back."""
    return [Row("hevc", i444=False), Row("av1"), Row("av2"), Row("h264"), Row("rfx"),
            Row("progressive")]


def normalize(rows) -> list[Row]:
    """Every codec once, in the order given, then the missing ones, off, in the client's own
    order and each with its own default mode (HEVC 4:2:0), which a tick gives back."""
    out, seen = [], set()
    for r in rows:
        if r.id in VIDEO and r.id not in seen:
            seen.add(r.id)
            out.append(replace(r, bits=r.bits if r.id == "hevc" and r.bits in BITS else "auto"))
    out += [replace(r, on=False) for r in default_rows() if r.id not in seen]
    return out


def gfx_value(rows) -> str:
    """What follows /gfx: for a list: the ticked codecs in its order, and nothing else: no
    ":off" for an unticked one (the owner, 2026-12-12): a /gfx list offers exactly the codecs
    it names. HEVC's bit depth needs a client of release-20261201.1 or later."""
    parts = []
    for r in rows:
        if not r.on:
            continue
        chroma = "i444" if r.i444 else "i420"
        if r.id in ("av1", "av2"):
            parts.append(f"{r.id.upper()}:{chroma}")
        elif r.id == "hevc":
            parts.append(f"HEVC:{chroma}" + ("" if r.bits == "auto" else f":{r.bits}"))
        elif r.id == "h264":
            parts += ["AVC444", "AVC420"] if r.i444 else ["AVC420"]
        else:
            parts.append("progressive" if r.id == "progressive" else "RFX")
    return ",".join(parts)


def keep_value(rows) -> str:
    """The /gfx setting for rows: gfx_value(), or NONE_SETTING when no row is ticked."""
    return gfx_value(rows) or NONE_SETTING


def order_value(rows) -> str:
    """The gfx_order setting: every row, the unticked ones too, in the list's order, each
    <id>:<on|off>:<i444|i420>:<bits>, so a row keeps its place and its mode while unticked."""
    return ",".join(f"{r.id}:{'on' if r.on else 'off'}:{'i444' if r.i444 else 'i420'}:{r.bits}"
                    for r in rows)


def order_rows(value: str) -> list[Row] | None:
    """The rows of a gfx_order setting; None when it is empty or not one."""
    rows = []
    for token in filter(None, (t.strip() for t in value.split(","))):
        parts = token.split(":")
        if (len(parts) != 4 or parts[0] not in VIDEO or parts[1] not in ("on", "off")
                or parts[2] not in ("i444", "i420") or parts[3] not in BITS):
            return None
        rows.append(Row(parts[0], parts[1] == "on", parts[2] == "i444", parts[3]))
    return normalize(rows) if rows else None


def settle(value: str, order: str = "") -> tuple[list[Row], str, str]:
    """The rows to show for a saved /gfx value and gfx_order, what they are (rows_of()'s kinds),
    and what follows /gfx: when it is a list. gfx_order counts while it still gives this /gfx
    value; otherwise the value was saved or changed by an earlier version (which knew no
    gfx_order), and parse() reads it as FreeRDP does: the same codecs are offered, named
    without the :off of 20261202.x to 20261207.3."""
    rows = order_rows(order) if order else None
    if value == NONE_SETTING:
        if rows is None or any(r.on for r in rows):
            rows = [replace(r, on=False) for r in default_rows()]
        return rows, "none", value
    if rows is not None and value not in (DEFAULT_SETTING, OFF_SETTING, "") \
            and gfx_value(rows) == value:
        return rows, "list", value
    rows, kind = rows_of(value)
    if kind != "list":
        return rows, kind, value
    # a value without :off already means what FreeRDP reads (a bare AV1 too: the best chroma
    # the client decodes), so it goes as it is; one with :off goes as its rows
    named_off = any((_mode(t.strip()) or (None,))[0] is False for t in value.split(","))
    return rows, kind, gfx_value(rows) if named_off else value


def _mode(token: str) -> tuple[bool | None, bool, str] | None:
    """<codec>[:i420|:i444|:on|:off][:8|:10] -> (on: None when only named, i444, bits)."""
    parts = token.split(":")[1:]
    if not parts:
        return None, True, "auto"
    head = parts[0].lower()
    if head in ("off", "false", "0"):
        return False, True, "auto"
    if head in ("on", "true", "1"):
        return True, True, "auto"
    if head not in ("i420", "i444"):
        return None
    bits = parts[1] if len(parts) > 1 else "auto"
    if bits not in ("8", "10", "auto"):
        return None
    return True, head == "i444", bits


def parse(value: str) -> list[Row] | None:
    """The rows a saved /gfx value stands for, as FreeRDP reads it (client/common/cmdline.c,
    parse_gfx_options, since release-20261120.2): the codecs named on, in their order, and every
    other one off, AV1 and AV2 too; a value that names only codecs :off (20261207.3 saved
    "AV2:off,AV1:off" for a list with nothing else ticked) keeps the older meaning, the client's
    own order without those. None for "(default)" and "off", and for a value this list can't
    show."""
    if value in (DEFAULT_SETTING, OFF_SETTING, ""):
        return None
    rows: dict[str, Row] = {}
    off: set[str] = set()
    for token in (t.strip() for t in value.split(",")):
        name = token.split(":")[0].lower()
        mode = _mode(token)
        if mode is None:
            return None
        on, i444, bits = mode
        cid = {"avc444": "h264", "avc444v2": "h264", "avc420": "h264"}.get(name, name)
        if cid not in VIDEO:
            return None
        if on is False:
            off.add(cid)
        elif name in ("avc444", "avc444v2"):
            rows["h264"] = Row("h264", True, True)
        elif name == "avc420":
            rows.setdefault("h264", Row("h264", True, False))
        elif name in ("av1", "av2", "hevc"):
            rows.setdefault(cid, Row(cid, True, i444, bits if cid == "hevc" else "auto"))
        else:
            rows.setdefault(cid, Row(cid))
    if not rows:  # nothing named on: the client's own order, less what is named off
        return [replace(r, on=r.id not in off) for r in default_rows()]
    return normalize(rows.values())


STRICT_ARG = "+gfx-codec-strict"  # disconnect when the server sends none of the ticked codecs
# how /help lists it: a switch, "+gfx-codec-strict" (off by default; "-" were it on), never
# "/gfx-codec-strict" (20261202.3 looked for that and refused every list); a client with it takes
# HEVC's bit depth too
STRICT_HELP = "gfx-codec-strict"


def rows_of(value: str) -> tuple[list[Row], str]:
    """The rows the Display tab shows for a saved value, and what it is: "auto" for the client's
    own choice ("Default order"), "off" for no graphics pipeline (a value earlier versions could
    save), "other" for a /gfx value this list can't show, "list" for a list."""
    if value in (DEFAULT_SETTING, ""):
        return default_rows(), "auto"
    if value == OFF_SETTING:
        return default_rows(), "off"
    rows = parse(value)
    return (rows, "list") if rows is not None else (default_rows(), "other")
