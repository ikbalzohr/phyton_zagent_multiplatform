"""Headless cartography tools for disk MXDs; never fall back to CURRENT.

Learned from real map jobs (Lab Dinkes, 2026-12-11): a reused .lyr lists
renderer classes that have no feature in the new area (phantom legend
entries), and ArcPy cannot trim them without destroying symbol colours.
These tools edit through ArcObjects in the file-worker lane instead.
"""
from mcp.types import ToolAnnotations

_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                         idempotent_hint=False, open_world_hint=True)
_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                        idempotent_hint=True, open_world_hint=True)


def _forbid_extra(mcp, name):
    tool = mcp._tool_manager._tools[name]
    model = tool.fn_metadata.arg_model
    model.model_config = dict(model.model_config, extra='forbid')
    model.model_rebuild(force=True)
    tool.parameters = model.model_json_schema(by_alias=True)


def register(mcp, s):
    @mcp.tool(annotations=_WRITE,
              meta={'zagent.mode_worker_timeout_seconds': {'headless': 300}})
    def arcmap_headless_legend_trim(mode: str, mxd_path: str,
                                    layer_name: str, data_frame: str = '',
                                    keep_values: list = None,
                                    output_mxd: str = '',
                                    in_place: bool = False):
        """Trim unique-value legend classes on a disk MXD, preserving symbols.

        keep_values empty: keep only classes present in the layer data
        (phantom classes from a reused .lyr are removed). Otherwise keep
        exactly keep_values. Remaining classes keep their exact colours,
        transparency and outlines (ArcObjects edit, not ArcPy classValues).
        Writes output_mxd, or "<stem> - legend trimmed.mxd" beside the
        input; edits the input itself only when in_place is true.
        Requires authenticated ArcMap write authority plus the
        headless-edit permission; does not grant CURRENT MXD save.
        """
        if mode != 'headless':
            return {'ok': False, 'code': 'HEADLESS_MODE_REQUIRED',
                    'message': 'Attached/CURRENT is not supported by this tool'}
        return s.headless_legend_trim(
            mxd_path=mxd_path, layer_name=layer_name,
            data_frame=data_frame, keep_values=keep_values,
            output_mxd=output_mxd, in_place=in_place)

    @mcp.tool(annotations=_READ,
              meta={'zagent.mode_worker_timeout_seconds': {'headless': 300}})
    def arcmap_headless_frame_qa(mode: str, mxd_path: str):
        """Read-only frame/basemap/legend QA for a disk MXD.

        Per data frame: how far the frame extent sticks out of the visible
        raster (basemap) footprint per side in metres (white-zone risk),
        and per visible unique-value layer the legend classes that are
        phantom (no feature at all) or absent from the frame extent.
        """
        if mode != 'headless':
            return {'ok': False, 'code': 'HEADLESS_MODE_REQUIRED',
                    'message': 'Attached/CURRENT is not supported by this tool'}
        return s.headless_frame_qa(mxd_path=mxd_path)

    _forbid_extra(mcp, 'arcmap_headless_legend_trim')
    _forbid_extra(mcp, 'arcmap_headless_frame_qa')
