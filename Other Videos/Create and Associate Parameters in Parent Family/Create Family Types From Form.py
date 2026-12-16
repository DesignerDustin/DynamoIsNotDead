# Create Family Types From Form.py   (CREATE NEW TYPES IN FAMILY)
# Revit 2025 (.NET 10) / Dynamo 3.3 / CPython3 (PythonNet 3) - run in the PARENT family document
#
# Creates parent family types (FamilyManager.NewType) for the nested type names picked in the
# parameter form's SECOND list (the optional types list). Takes the form's User Inputs directly.
#
# IN[0]  User Inputs of the parameter form: [[parameter names], [type names]] - the types list is
#        only on the form when there are nested types the parent doesn't have yet
# OUT    null  -> the form was cancelled, closed with the X or not shown
#                 (the parameter script then changes nothing)
#        list  -> one line per picked name: "CREATED TYPE: <name>" or "TYPE ALREADY EXISTS: <name>"
#                 (empty list = OK with no types picked, or no types list on the form)
#
# Idempotent: names that already exist as a type (ignoring case) are skipped, and no
# transaction opens when there is nothing to create. The type that was current before
# the run stays current. Problems are raised together AFTER the transaction closes.

import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitServices")

from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager

doc = DocumentManager.Instance.CurrentDBDocument

SKIP_TEXT = "Set toggle to true!"
TYPES_INPUT = 1          # the types list is the form's second input


def flatten(value):
    """Single item, list or list of lists -> flat Python list."""
    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(flatten(item))
        return result
    return [value]


def is_blank(item):
    """Nulls, empty List Create slots and blank text."""
    if item is None:
        return True
    if type(item).__name__ == "StackValue":
        return True
    if isinstance(item, str) and item.strip() == "":
        return True
    return False


def form_finished(raw):
    """OK gives one item per form input; Cancel gives null, the X gives [], toggle off gives the text."""
    if not isinstance(raw, list) or len(raw) == 0:
        return False
    for item in flatten(raw):
        if isinstance(item, str) and item == SKIP_TEXT:
            return False
    return True


if not doc.IsFamilyDocument:
    raise ValueError("Run this graph in the Family Editor. "
                     "The active document is a project, not a family.")

if not form_finished(IN[0]):
    OUT = None
else:
    errors = []
    statuses = []

    picked = IN[0][TYPES_INPUT] if len(IN[0]) > TYPES_INPUT else []
    names = []
    for item in flatten(picked):
        if is_blank(item):
            continue
        if not isinstance(item, str):
            errors.append("Not a type name ({0}): {1}".format(type(item).__name__, item))
            continue
        name = item.strip()
        if name.upper() not in [known.upper() for known in names]:
            names.append(name)

    manager = doc.FamilyManager
    existing = {}
    for family_type in manager.Types:
        existing[family_type.Name.upper()] = family_type.Name

    to_create = []
    for name in names:
        if name.upper() in existing:
            statuses.append("TYPE ALREADY EXISTS: " + existing[name.upper()])
        else:
            to_create.append(name)

    if to_create:
        TransactionManager.Instance.EnsureInTransaction(doc)
        try:
            original_type = manager.CurrentType
            for name in to_create:
                try:
                    manager.NewType(name)
                    statuses.append("CREATED TYPE: " + name)
                except Exception as ex:
                    errors.append("'{0}' could not be created: {1}".format(name, ex))
            if original_type is not None:
                manager.CurrentType = original_type
        finally:
            TransactionManager.Instance.TransactionTaskDone()

    if errors:
        raise Exception("{0} type(s) created or already there. "
                        "These could not be created:\n".format(len(statuses)) + "\n".join(errors))

    OUT = statuses