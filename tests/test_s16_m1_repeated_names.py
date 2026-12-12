# Message measured in Power BI (audit plan M1); when the error is raised (eager) is the engine's existing behaviour.
from analytics_studio.m_engine.evaluator import evaluate_to_text

T = '#table({"k","v"},{{"a",1},{"a",2},{"b",3}})'


def test_table_group_aggregate_collides_with_key():
    expr = f"Table.Group({T}," + '{"k"},{{"k", each List.Sum([v])}})'
    assert evaluate_to_text(expr) == "ERR:Expression.Error: The field 'k' already exists in the record."


def test_table_group_duplicate_aggregate_names():
    expr = f"Table.Group({T}," + '{"k"},{{"s", each List.Sum([v])},{"s", each List.Count([v])}})'
    assert evaluate_to_text(expr) == "ERR:Expression.Error: The field 's' already exists in the record."


def test_table_duplicate_column_collides_with_other_column():
    expr = f"Table.DuplicateColumn({T}," + '"v","k")'
    assert evaluate_to_text(expr) == "ERR:Expression.Error: The field 'k' already exists in the record."


def test_table_duplicate_column_collides_with_source_column():
    expr = f"Table.DuplicateColumn({T}," + '"v","v")'
    assert evaluate_to_text(expr) == "ERR:Expression.Error: The field 'v' already exists in the record."


def test_non_colliding_duplicate_column_and_group():
    dup_cols = evaluate_to_text(f"Table.ColumnNames(Table.DuplicateColumn({T}," + '"v","w"))')
    assert dup_cols == 'V:list:[text:"k",text:"v",text:"w"]'

    grouped = evaluate_to_text(f"Table.Group({T}," + '{"k"},{{"s", each List.Sum([v])}})')
    assert grouped == 'V:table:cols=["k":"any","s":"any"];rows=[list:[text:"a",number:3],list:[text:"b",number:3]]'
