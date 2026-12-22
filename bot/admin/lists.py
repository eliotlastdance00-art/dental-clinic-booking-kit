"""The editable list pattern shared by services and education: Add, Remove, Move up and Move down.

Every button is a submit button of the page's own form (name="list_op"), so the list works without JavaScript and
whatever the doctor typed in the other rows travels with it. Add only shows one empty row (nothing to save yet);
Remove and the moves are applied to the posted rows and then saved like a normal Save, so the version history
(Undo) can bring a removed row back."""
from __future__ import annotations

import re

from .forms import SimpleForm

_OP = re.compile(r"^(add|up|down|remove)(?::(\d{1,3}))?$")


def parse(value) -> tuple[str, int] | None:
    """ "add", "up:2", "down:0", "remove:3" -> (kind, index); anything else -> None."""
    m = _OP.match(str(value or ""))
    if not m or (m.group(1) != "add") != (m.group(2) is not None):
        return None
    return m.group(1), int(m.group(2) or 0)


def rows_count(form, columns: list[str]) -> int:
    return max((len(form.getall(c, [])) for c in columns), default=0)


def apply(form, columns: list[str], kind: str, index: int) -> tuple[SimpleForm, int | None]:
    """The posted form with one row moved or removed in every column of the list (other fields unchanged).
    Returns the new form and the row's new index (None when removed or when the index is out of range)."""
    n = rows_count(form, columns)
    data = {k: list(form.getall(k, [])) for k in dict.fromkeys(form.keys())}
    data.pop("list_op", None)
    if not 0 <= index < n:
        return SimpleForm(data), None
    target = {"up": index - 1, "down": index + 1}.get(kind, index)
    if not 0 <= target < n:
        return SimpleForm(data), index                  # the first row cannot go up, the last cannot go down
    for col in columns:
        vals = data.get(col, [])
        vals += [""] * (n - len(vals))
        if kind == "remove":
            del vals[index]
        else:
            vals[index], vals[target] = vals[target], vals[index]
        data[col] = vals
    return SimpleForm(data), (None if kind == "remove" else target)
