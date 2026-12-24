from __future__ import annotations

from typing import TYPE_CHECKING

from t4_devkit.schema.v1 import Manifest

from ..checker import ManifestChecker, RuleID, RuleName, Severity
from ..registry import CHECKERS
from ..result import Reason

if TYPE_CHECKING:
    from ..context import SanityContext


__all__ = ["STR013"]


@CHECKERS.register()
class STR013(ManifestChecker):
    """A checker of STR013."""

    id = RuleID("STR013")
    name = RuleName("manifest-files-complete")
    severity = Severity.WARNING
    description = (
        "Every file under 'annotation/', 'data/', 'map/' and 'input_bag/' is listed in "
        "'manifest.json'."
    )

    def check(self, context: SanityContext) -> list[Reason] | None:
        data_root = context.data_root.unwrap()
        listed = set(context.manifest.unwrap().listed_paths())
        # a set: the point label files are under 'annotation/' and an asset folder of their own
        paths = {
            filepath.relative_to(data_root).as_posix()
            for directory in ("annotation", *Manifest.ASSET_DIRS)
            for filepath in data_root.joinpath(directory).rglob("*")
            if filepath.is_file()
        }
        return [Reason(f"File not listed: {path}") for path in sorted(paths - listed)] or None
