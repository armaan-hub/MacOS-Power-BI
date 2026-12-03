"""Real-looking Power Query scripts over a four-row sales table (LIM1 test 9 input).

The scripts were written from memory of common Power Query steps, not captured from Power BI. They are used only to
check that the default work budget does not stop ordinary queries.
"""

from __future__ import annotations

from analytics_studio.file_import import ImportCandidate

H=["Region","Product","Qty","Price","OrderDate","Code"]
T={"Region":"text","Product":"text","Qty":"whole_number","Price":"decimal_number","OrderDate":"date","Code":"text"}
R=[["North","Pen",2,1.5,"2026-01-05","AB-12"],["South","Ink",5,3.25,"2026-02-10","CD-34"],["North","Pad",1,2.0,"2026-03-15","EF-56"],["East","Pen",4,1.5,"2025-12-20","GH-78"]]
S='#"Sales"'
def q(*steps):
    lines=["Source = "+S]; prev="Source"
    for i,s in enumerate(steps):
        n='#"Step%d"'%(i+1)
        lines.append(n+" = "+s.replace("PREV",prev)); prev=n
    return "let\n    "+",\n    ".join(lines)+"\nin\n    "+prev
C = {
 "changed type": q('Table.TransformColumnTypes(PREV,{{"Qty", Int64.Type}, {"Price", type number}, {"OrderDate", type date}})'),
 "changed type with locale": q('Table.TransformColumnTypes(PREV,{{"Price", type text}}, "en-US")'),
 "removed columns": q('Table.RemoveColumns(PREV,{"Code"})'),
 "removed other columns": q('Table.SelectColumns(PREV,{"Region", "Qty"})'),
 "renamed columns": q('Table.RenameColumns(PREV,{{"Qty", "Quantity"}})'),
 "reordered columns": q('Table.ReorderColumns(PREV,{"Product", "Region", "Qty", "Price", "OrderDate", "Code"})'),
 "filtered rows (text)": q('Table.SelectRows(PREV, each ([Region] = "North"))'),
 "filtered rows (number, and)": q('Table.SelectRows(PREV, each [Qty] > 1 and [Region] <> "East")'),
 "filtered rows (date)": q('Table.SelectRows(PREV, each [OrderDate] >= #date(2026, 1, 1))'),
 "filtered rows (text contains)": q('Table.SelectRows(PREV, each Text.Contains([Product], "P"))'),
 "sorted rows": q('Table.Sort(PREV,{{"Region", Order.Ascending}, {"Qty", Order.Descending}})'),
 "removed duplicates": q('Table.Distinct(PREV, {"Region"})'),
 "replaced value": q('Table.ReplaceValue(PREV,"North","N",Replacer.ReplaceText,{"Region"})'),
 "replaced errors": q('Table.ReplaceErrorValues(PREV, {{"Qty", 0}})'),
 "removed errors": q('Table.RemoveRowsWithErrors(PREV, {"Qty"})'),
 "split by delimiter": q('Table.SplitColumn(PREV, "Code", Splitter.SplitTextByDelimiter("-", QuoteStyle.Csv), {"Code.1", "Code.2"})'),
 "merged columns": q('Table.CombineColumns(PREV,{"Region", "Product"},Combiner.CombineTextByDelimiter(" ", QuoteStyle.None),"Merged")'),
 "inserted merged column": q('Table.AddColumn(PREV, "Merged", each Text.Combine({[Region], [Product]}, " "), type text)'),
 "trimmed text": q('Table.TransformColumns(PREV,{{"Region", Text.Trim, type text}})'),
 "uppercased": q('Table.TransformColumns(PREV,{{"Region", Text.Upper, type text}})'),
 "added prefix": q('Table.TransformColumns(PREV, {{"Code", each "X" & _, type text}})'),
 "text before delimiter": q('Table.TransformColumns(PREV, {{"Code", each Text.BeforeDelimiter(_, "-"), type text}})'),
 "first characters": q('Table.TransformColumns(PREV, {{"Code", each Text.Start(_, 2), type text}})'),
 "inserted text length": q('Table.AddColumn(PREV, "Length", each Text.Length([Product]), Int64.Type)'),
 "rounded": q('Table.TransformColumns(PREV,{{"Price", each Number.Round(_, 1), type number}})'),
 "multiply column": q('Table.TransformColumns(PREV, {{"Price", each _ * 2, type number}})'),
 "custom column (arithmetic)": q('Table.AddColumn(PREV, "Total", each [Qty] * [Price])'),
 "custom column typed": q('Table.AddColumn(PREV, "Total", each [Qty] * [Price], type number)'),
 "custom column if": q('Table.AddColumn(PREV, "Size", each if [Qty] > 2 then "Big" else "Small")'),
 "conditional column": q('Table.AddColumn(PREV, "Size", each if [Qty] > 3 then "High" else if [Qty] > 1 then "Mid" else "Low")'),
 "custom column list function": q('Table.AddColumn(PREV, "S", each List.Sum({[Qty], [Price]}), type number)'),
 "custom column text function": q('Table.AddColumn(PREV, "S", each Text.PadStart([Product], 5, "*"), type text)'),
 "custom column date function": q('Table.AddColumn(PREV, "D", each Date.AddDays([OrderDate], 7), type date)'),
 "sum of columns": q('Table.AddColumn(PREV, "Addition", each List.Sum({[Qty], [Price]}), type number)'),
 "index column": q('Table.AddIndexColumn(PREV, "Index", 1, 1, Int64.Type)'),
 "duplicated column": q('Table.DuplicateColumn(PREV, "Region", "Region - Copy")'),
 "year": q('Table.AddColumn(PREV, "Year", each Date.Year([OrderDate]), Int64.Type)'),
 "month name": q('Table.AddColumn(PREV, "Month Name", each Date.MonthName([OrderDate]), type text)'),
 "date to year (transform)": q('Table.TransformColumns(PREV,{{"OrderDate", Date.Year, Int64.Type}})'),
 "start of month": q('Table.TransformColumns(PREV,{{"OrderDate", Date.StartOfMonth, type date}})'),
 "group count": q('Table.Group(PREV, {"Region"}, {{"Count", each Table.RowCount(_), Int64.Type}})'),
 "group sum": q('Table.Group(PREV, {"Region"}, {{"Total", each List.Sum([Qty]), type nullable number}})'),
 "group several": q('Table.Group(PREV, {"Region", "Product"}, {{"Total", each List.Sum([Qty]), type nullable number}, {"Avg", each List.Average([Price]), type nullable number}, {"Max", each List.Max([OrderDate]), type nullable date}})'),
 "group all rows": q('Table.Group(PREV, {"Region"}, {{"All", each _, type table [Region=nullable text, Product=nullable text]}})'),
 "pivot": q('Table.Pivot(PREV, List.Distinct(PREV[Product]), "Product", "Qty", List.Sum)'),
 "unpivot": q('Table.Unpivot(PREV, {"Qty", "Price"}, "Attribute", "Value")'),
 "unpivot other": q('Table.UnpivotOtherColumns(PREV, {"Region", "Product", "OrderDate", "Code"}, "Attribute", "Value")'),
 "fill down": q('Table.FillDown(PREV,{"Region"})'),
 "transpose": q('Table.Transpose(PREV)'),
 "demote and promote headers": q('Table.DemoteHeaders(PREV)','Table.PromoteHeaders(PREV, [PromoteAllScalars=true])'),
 "keep first rows": q('Table.FirstN(PREV,2)'),
 "remove top rows": q('Table.Skip(PREV,1)'),
 "remove bottom rows": q('Table.RemoveLastN(PREV,1)'),
 "remove blank rows": q('Table.SelectRows(PREV, each not List.IsEmpty(List.RemoveMatchingItems(Record.FieldValues(_), {"", null})))'),
 "reverse rows": q('Table.ReverseRows(PREV)'),
 "several steps chained": q('Table.TransformColumnTypes(PREV,{{"Qty", Int64.Type}})','Table.AddColumn(PREV, "Total", each [Qty] * [Price], type number)','Table.SelectRows(PREV, each [Total] > 2)','Table.Group(PREV, {"Region"}, {{"Sales", each List.Sum([Total]), type nullable number}})','Table.Sort(PREV,{{"Sales", Order.Descending}})'),
}


def cand() -> ImportCandidate:
    return ImportCandidate(kind="csv", headers=list(H), rows=[dict(zip(H, r)) for r in R], options={"name": "Sales"}, notices=[])
