"""Own tests (brief SF1c, items A1, A2, B1 and B4): the error record fields of the null trace message, the arity errors
of library and call-machinery functions, and the argument forcing before an arity error.

These are not saved Power BI answers. Each expected text is quoted from a Power BI answer of the TASK 104 batches
(row ids in the comments); those rows are not in tests/pq_small_fns_answers.json yet.
"""
import pytest

from analytics_studio.m_engine import evaluate_to_text


@pytest.mark.parametrize("expr, expected", [
    # A1: a null trace message is a conversion error (rows a0686-a0689).
    ('(try Diagnostics.Trace(8,null,1))[Error][Detail]', 'V:record:["Value"=null,"Type"=type]'),
    ('(try Diagnostics.Trace(8,null,1))[Error][#"Message.Format"]',
     'V:text:"We cannot convert the value #{0} to type #{1}."'),
    ('(try Diagnostics.Trace(8,null,1))[Error][#"Message.Parameters"]', 'V:list:[text:"null",text:"Any"]'),
    ('(try Diagnostics.Trace(8,null,1))[Error][ErrorCode]', 'V:text:"10277"'),
    ('(try Diagnostics.Trace(8,null,1))[Error][Message]', 'V:text:"We cannot convert the value null to type Any."'),
    # A2: no optional parameters, code 10065 (rows a0714-a0716, a0777-a0779).
    ('(try Diagnostics.Trace(8,"m",(x)=>x,true))[Error][Detail]',
     'V:record:["Pattern"=null,"Arguments"=list:[]]'),
    ('(try Diagnostics.Trace(8,"m",(x)=>x,true))[Error][#"Message.Parameters"]', 'V:list:[number:0,number:1]'),
    ('(try Diagnostics.Trace(8,"m",(x)=>x,true))[Error][ErrorCode]', 'V:text:"10065"'),
    ('(try Function.InvokeWithErrorContext((x)=>x,"c"))[Error][#"Message.Format"]',
     'V:text:"#{0} arguments were passed to a function which expects #{1}."'),
    # A2: range form, code 10067 (rows a0812-a0815, List.Sum).
    ('(try Function.InvokeWithErrorContext(List.Sum,"c"))[Error][#"Message.Format"]',
     'V:text:"#{0} arguments were passed to a function which expects between #{1} and #{2}."'),
    ('(try Function.InvokeWithErrorContext(List.Sum,"c"))[Error][#"Message.Parameters"]',
     'V:list:[number:0,number:1,number:2]'),
    ('(try Function.InvokeWithErrorContext(List.Sum,"c"))[Error][ErrorCode]', 'V:text:"10067"'),
    # B4: arguments passed to the call machinery (rows a0749-a0752, a0756-a0759, a0798-a0801, a0833-a0836,
    # a0854-a0857).
    ('(try Diagnostics.Trace(8,"m"))[Error][Detail]',
     'V:record:["Pattern"=null,"Arguments"=list:[number:8,text:"m"]]'),
    ('(try Diagnostics.Trace(8,"m"))[Error][#"Message.Parameters"]', 'V:list:[number:2,number:3,number:4]'),
    ('(try Diagnostics.Trace(8,"m"))[Error][ErrorCode]', 'V:text:"10067"'),
    ('(try Diagnostics.Trace(8,"m",1,true,2))[Error][#"Message.Parameters"]',
     'V:list:[number:5,number:3,number:4]'),
    ('(try Function.InvokeWithErrorContext(()=>1))[Error][Detail]',
     'V:record:["Pattern"=null,"Arguments"=list:[function]]'),
    ('(try Function.InvokeWithErrorContext(()=>1))[Error][#"Message.Parameters"]', 'V:list:[number:1,number:2]'),
    ('(try Function.InvokeWithErrorContext(()=>1))[Error][ErrorCode]', 'V:text:"10065"'),
    ('(try Table.WithErrorContext(1))[Error][Detail]',
     'V:record:["Pattern"=null,"Arguments"=list:[number:1]]'),
    ('(try Table.WithErrorContext(1))[Error][#"Message.Parameters"]', 'V:list:[number:1,number:2]'),
    ('(try Variable.Value())[Error][Detail]', 'V:record:["Pattern"=null,"Arguments"=list:[]]'),
    ('(try Variable.Value())[Error][#"Message.Parameters"]', 'V:list:[number:0,number:1]'),
    ('(try Variable.Value())[Error][ErrorCode]', 'V:text:"10065"'),
    ('(try Variable.ValueOrDefault(1,2,3))[Error][#"Message.Parameters"]', 'V:list:[number:3,number:1,number:2]'),
    ('(try Variable.ValueOrDefault(1,2,3))[Error][ErrorCode]', 'V:text:"10067"'),
])
def test_error_record_fields(expr, expected):
    assert evaluate_to_text(expr) == expected


# B1: every passed argument is forced, in order, before the arity error (rows a0407, a0414, a0479, a0480, a0539).
@pytest.mark.parametrize("expr, expected", [
    ('Function.InvokeWithErrorContext(error "F","c","d")', 'ERR:Expression.Error: F'),
    ('Function.InvokeWithErrorContext(()=>1,"c",error "e3")', 'ERR:Expression.Error: e3'),
    ('Variable.Value(error "I","y")', 'ERR:Expression.Error: I'),
    ('Variable.Value(5,error "e2")', 'ERR:Expression.Error: e2'),
    ('Variable.ValueOrDefault(error "I",error "D",error "e3")', 'ERR:Expression.Error: I'),
])
def test_arguments_are_forced_before_the_arity_error(expr, expected):
    assert evaluate_to_text(expr) == expected


def test_arity_error_without_error_arguments_keeps_its_message():
    assert evaluate_to_text('(try Variable.Value(5,6))[Error][Message]') == \
        'V:text:"2 arguments were passed to a function which expects 1."'
