# Create And Associate Nested Parameters.py  (rev. 3 - works with the optional types list)
# Revit 2025 (.NET 10) / Dynamo 3.x / CPython3 (PythonNet 3) - run in the PARENT family document
#
# IN[0] = the picked nested family instance (element, list or list of lists; [] = nothing picked)
# IN[1] = User Inputs of the parameter form: [[parameter names], [type names]]. Only the FIRST
#         input (the parameter list) is read here; null, [] and "Set toggle to true!" = do nothing
# IN[2] = OUT of CREATE NEW TYPES IN FAMILY (wait-for). null = the form was cancelled, closed or
#         not shown, so nothing is changed. Its "CREATED TYPE: <name>" lines tell this script
#         which parent types are new in this run.
# OUT   = one result line per picked name
#
# For each picked name:
#   1. finds the nested instance or type parameter with that name
#   2. if the parent has no family parameter with that name, creates one with the same spec
#      (or family-type category), group (empty ForgeTypeId = "Other") and instance/type setting
#   3a. parameter Revit lets you associate: when the parent parameter was just created, fills every
#       parent type (instance parameter: the placed instance's value; type parameter: the value of
#       the nested type with the same name, ignoring case, else the nested type the instance uses),
#       then associates it. Parent types created in this run also get the matching nested type's
#       value for picked type parameters that already existed. Other existing values are kept.
#   3b. parameter driven by a formula in the nested family (read-only on the instance, so it can't
#       be associated): copies the nested family's formula onto the parent parameter. Formulas are
#       set after every picked parameter exists, so they can use each other. A parent parameter
#       that already has a different formula is left alone and reported.
# The nested family is opened (EditFamily) only when a formula is needed, read, and closed again.
# Idempotent: a second run finds the parameters, formulas and associations and changes nothing.
# Problems are collected and raised together after the transaction, so the good ones are kept.
# A formula parameter whose formula can't be set yet is kept (no formula) and reported: pick the
# parameters the formula uses and run again - the next run sets it.

import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitServices")

import System
from Autodesk.Revit.DB import (BuiltInParameter, Category, ElementId, FamilyInstance,
                               FamilyParameter, StorageType)
from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager

doc = DocumentManager.Instance.CurrentDBDocument
SKIP_TEXT = "Set toggle to true!"
PARAMETERS_INPUT = 0     # the parameter list is the form's first input
CREATED_PREFIX = "CREATED TYPE: "


def flatten(items):
    """Single item, list or list of lists -> flat list. None and empty List Create slots are dropped."""
    if items is None or type(items).__name__ == "StackValue":
        return []
    if not isinstance(items, list):
        return [items]
    flat = []
    for item in items:
        flat.extend(flatten(item))
    return flat


def unwrap(item):
    if item is None or type(item).__name__ == "StackValue":
        return None
    return UnwrapElement(item)


def enum_name(enum_type, value):
    # PythonNet 3 hands .NET enum properties back as ints
    return System.Enum.GetName(clr.GetClrType(enum_type), value)


def type_name(element_type):
    """ElementType.Name is unreliable through the API - read the type name parameter."""
    parameter = element_type.get_Parameter(BuiltInParameter.ALL_MODEL_TYPE_NAME)
    name = parameter.AsString() if parameter is not None else None
    return name if name else element_type.Name


def describe(element):
    return "{0} {1}".format(element.GetType().Name, element.Id.Value)


def parameters_by_name(element):
    found = {}
    if element is None:
        return found
    for parameter in element.Parameters:
        found.setdefault(parameter.Definition.Name, []).append(parameter)
    return found


def pick_parameter(candidates, family_manager):
    """Prefer a parameter Revit allows to be associated (built-in and read-only ones can't be)."""
    for parameter in candidates:
        if family_manager.CanElementParameterBeAssociated(parameter):
            return parameter
    return candidates[0]


def read_value(parameter):
    """Value in Revit internal units, so no unit conversion is needed when it is copied."""
    if not parameter.HasValue:
        return None, None
    kind = enum_name(StorageType, parameter.StorageType)
    if kind == "Double":
        return kind, parameter.AsDouble()
    if kind == "Integer":
        return kind, parameter.AsInteger()
    if kind == "String":
        return kind, parameter.AsString()
    if kind == "ElementId":
        return kind, parameter.AsElementId()
    return None, None


def set_value(family_manager, family_parameter, kind, value):
    if kind == "Double":
        family_manager.Set.Overloads[FamilyParameter, System.Double](family_parameter, float(value))
    elif kind == "Integer":
        family_manager.Set.Overloads[FamilyParameter, System.Int32](family_parameter, int(value))
    elif kind == "String":
        family_manager.Set.Overloads[FamilyParameter, System.String](family_parameter, value)
    elif kind == "ElementId":
        family_manager.Set.Overloads[FamilyParameter, ElementId](family_parameter, value)


def add_family_parameter(family_manager, name, element_parameter, is_instance):
    definition = element_parameter.Definition
    group_id = definition.GetGroupTypeId()   # empty ForgeTypeId = "Other", accepted in Revit 2024+
    data_type = definition.GetDataType()
    if Category.IsBuiltInCategory(data_type):
        # Family Type parameter: the data type is a category id, so use the Category overload
        category = Category.GetCategory(doc, Category.GetBuiltInCategory(data_type))
        return family_manager.AddParameter(name, group_id, category, is_instance)
    return family_manager.AddParameter(name, group_id, data_type, is_instance)


def read_nested_formulas(nested_instance, names):
    """name -> formula text from the nested family's own Family Types. EditFamily needs the parent
    document to have no open transaction, so Dynamo's transaction is closed first."""
    formulas = {}
    if not names:
        return formulas
    symbol = doc.GetElement(nested_instance.GetTypeId())
    family = symbol.Family if symbol is not None else None
    if family is None or not family.IsEditable:
        return formulas
    TransactionManager.Instance.ForceCloseTransaction()
    nested_doc = doc.EditFamily(family)
    try:
        nested_manager = nested_doc.FamilyManager
        for name in names:
            family_parameter = nested_manager.get_Parameter(name)
            if family_parameter is not None and family_parameter.Formula:
                formulas[name] = family_parameter.Formula
    finally:
        nested_doc.Close(False)
    return formulas


# ---------------- inputs ----------------
if not doc.IsFamilyDocument:
    raise TypeError("Run this graph in the PARENT family (Family Editor), not in a project.")

nested_instances = []
for item in flatten(IN[0]):
    element = unwrap(item)
    if element is None:
        continue
    if not isinstance(element, FamilyInstance):
        raise TypeError("IN[0] needs a nested family instance, got " + describe(element))
    nested_instances.append(element)

form_values = IN[1] if isinstance(IN[1], list) else []
types_done = IN[2] is not None and type(IN[2]).__name__ != "StackValue"
created_types = []
for item in flatten(IN[2]) if types_done else []:
    if isinstance(item, str) and item.startswith(CREATED_PREFIX):
        created_types.append(item[len(CREATED_PREFIX):].strip().upper())

picked_names = []
for item in (flatten(form_values[PARAMETERS_INPUT]) if types_done and len(form_values) > PARAMETERS_INPUT else []):
    if not isinstance(item, str):
        continue
    name = item.strip()
    if name == "" or name == SKIP_TEXT or name in picked_names:
        continue
    picked_names.append(name)

results = []
errors = []

if nested_instances and picked_names:
    nested = nested_instances[0]
    nested_type = doc.GetElement(nested.GetTypeId())
    family_manager = doc.FamilyManager
    instance_parameters = parameters_by_name(nested)
    type_parameters = parameters_by_name(nested_type)
    nested_text = describe(nested)

    # nested types loaded in the parent, by upper-case name - source of the type parameter values
    nested_symbols = {}
    if nested_type is not None:
        for symbol_id in nested_type.Family.GetFamilySymbolIds():
            symbol = doc.GetElement(symbol_id)
            if symbol is not None:
                nested_symbols[type_name(symbol).upper()] = symbol

    def source_for(element_parameter, is_instance, parent_type_name):
        """Parameter whose value goes into the given parent type."""
        if is_instance:
            return element_parameter
        symbol = nested_symbols.get(parent_type_name.upper())
        if symbol is None:
            return element_parameter
        same = symbol.get_Parameter(element_parameter.Definition)
        return same if same is not None else element_parameter

    # sort the picks: associate (writable on the instance) or copy a formula (read-only)
    to_associate = []    # (name, element parameter, is_instance)
    read_only = []       # (name, element parameter, is_instance)
    for name in picked_names:
        if name in instance_parameters:
            element_parameter = pick_parameter(instance_parameters[name], family_manager)
            is_instance = True
        elif name in type_parameters:
            element_parameter = pick_parameter(type_parameters[name], family_manager)
            is_instance = False
        else:
            errors.append("'{0}': not found on {1} or its type".format(name, nested_text))
            continue
        if family_manager.CanElementParameterBeAssociated(element_parameter):
            to_associate.append((name, element_parameter, is_instance))
        else:
            read_only.append((name, element_parameter, is_instance))

    # read formulas BEFORE the transaction - EditFamily can't run inside one
    formulas = read_nested_formulas(nested, [item[0] for item in read_only])
    to_formula = []
    for name, element_parameter, is_instance in read_only:
        if name in formulas:
            to_formula.append((name, element_parameter, is_instance, formulas[name]))
        else:
            errors.append("'{0}': read-only on {1} and has no formula in the nested family "
                          "(reporting or built-in parameter) - it can't be associated or copied".format(name, nested_text))

    family_types = [family_type for family_type in family_manager.Types]
    TransactionManager.Instance.EnsureInTransaction(doc)
    original_type = family_manager.CurrentType
    try:
        # pass 1: parameters that get associated - create (+ value once), then associate
        for name, element_parameter, is_instance in to_associate:
            # read the values BEFORE associating - association makes the nested value follow the parent
            values = []
            for family_type in family_types:
                values.append((family_type, read_value(source_for(element_parameter, is_instance, family_type.Name))))
            family_parameter = family_manager.get_Parameter(name)
            created = False
            try:
                if family_parameter is None:
                    family_parameter = add_family_parameter(family_manager, name, element_parameter, is_instance)
                    created = True
                    fill_types = family_types
                elif not is_instance and created_types:
                    fill_types = [family_type for family_type in family_types if family_type.Name.upper() in created_types]
                else:
                    fill_types = []
                for family_type, (kind, value) in values:
                    if family_type in fill_types and kind is not None and value is not None:
                        family_manager.CurrentType = family_type
                        set_value(family_manager, family_parameter, kind, value)

                current = family_manager.GetAssociatedFamilyParameter(element_parameter)
                if current is not None and current.Id.Value == family_parameter.Id.Value:
                    results.append("ALREADY ASSOCIATED: " + name)
                    continue

                family_manager.AssociateElementParameterToFamilyParameter(element_parameter, family_parameter)
                results.append(("CREATED AND ASSOCIATED: " if created else "ASSOCIATED TO EXISTING PARAMETER: ") + name)
            except Exception as ex:
                if created and family_parameter is not None:
                    try:
                        family_manager.RemoveParameter(family_parameter)   # leave no orphan parameter behind
                    except Exception:
                        pass
                errors.append("'{0}': {1} ({2})".format(name, str(ex).strip(), nested_text))

        # pass 2: create every formula parameter first, so formulas can use each other
        formula_parameters = []    # (name, family parameter, formula, created)
        for name, element_parameter, is_instance, formula in to_formula:
            family_parameter = family_manager.get_Parameter(name)
            created = False
            try:
                if family_parameter is None:
                    family_parameter = add_family_parameter(family_manager, name, element_parameter, is_instance)
                    created = True
                formula_parameters.append((name, family_parameter, formula, created))
            except Exception as ex:
                errors.append("'{0}': could not create the parent parameter - {1}".format(name, str(ex).strip()))

        # pass 3: set the formulas
        for name, family_parameter, formula, created in formula_parameters:
            existing = (family_parameter.Formula or "").strip()
            if existing == formula.strip():
                results.append("FORMULA ALREADY SET: {0} = {1}".format(name, formula))
                continue
            if existing:
                results.append("KEPT EXISTING FORMULA: {0} = {1} (nested family has: {2})".format(name, existing, formula))
                continue
            try:
                if not family_parameter.CanAssignFormula:
                    raise Exception("Revit does not allow a formula on this parameter")
                family_manager.SetFormula(family_parameter, formula)
                results.append(("CREATED WITH FORMULA: " if created else "FORMULA ADDED: ") + "{0} = {1}".format(name, formula))
            except Exception as ex:
                errors.append("'{0}': {1}formula '{2}' could not be set - {3}. Pick the parameters it uses "
                              "and run again.".format(name, "parameter created, but " if created else "", formula, str(ex).strip()))
    finally:
        if original_type is not None:
            family_manager.CurrentType = original_type
        TransactionManager.Instance.TransactionTaskDone()

if errors:
    raise Exception("These parameters could not be created, associated or given their formula:\n" + "\n".join(errors) +
                    ("\n\nDone:\n" + "\n".join(results) if results else ""))

OUT = results