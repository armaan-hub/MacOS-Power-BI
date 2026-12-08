"""PARQ1 test data: the 162 parquet files the saved Power BI answers read, written with pyarrow.

Generated from the measured probe scripts (gen_pq.py and gen_pq2.py, the same statements, wrapped in one function).
generate(out_dir) writes every file into out_dir and nothing else.
"""
import datetime as dt
import math
import os
import random
import shutil
from decimal import Decimal as Dc

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq


def generate(out_dir):
    global O
    random.seed(1)
    O = str(out_dir).rstrip("/") + "/"
    def w(name, arr_or_table, **kw):
        t = arr_or_table if isinstance(arr_or_table, pa.Table) else pa.table({"c": arr_or_table})
        pq.write_table(t, O+name+".parquet", **kw)
    S={}
    S["int8"]=pa.array([1,-128,127,None],pa.int8())
    S["int16"]=pa.array([1,-32768,32767,None],pa.int16())
    S["int32"]=pa.array([1,-2**31,2**31-1,None],pa.int32())
    S["int64"]=pa.array([1,-2**63,2**63-1,None],pa.int64())
    S["uint8"]=pa.array([0,255,7,None],pa.uint8())
    S["uint16"]=pa.array([0,65535,7,None],pa.uint16())
    S["uint32"]=pa.array([0,2**32-1,7,None],pa.uint32())
    S["uint64"]=pa.array([0,2**64-1,7,None],pa.uint64())
    S["float32"]=pa.array([1.5,-0.1,3.4e38,None],pa.float32())
    S["float64"]=pa.array([1.5,-0.1,1.7e308,None],pa.float64())
    S["float_special"]=pa.array([float("nan"),float("inf"),float("-inf"),-0.0,None],pa.float64())
    S["bool"]=pa.array([True,False,None],pa.bool_())
    S["string"]=pa.array(["a","","héllo ünï 日本 😀",None,"  sp  ","line1\nline2"],pa.string())
    S["large_string"]=pa.array(["a","",None,"x"*100],pa.large_string())
    S["binary"]=pa.array([b"\x00\x01\xff",b"",None,b"abc"],pa.binary())
    S["large_binary"]=pa.array([b"ab",None],pa.large_binary())
    S["fixed_binary"]=pa.array([b"abcd",b"\x00\x00\x00\x01",None],pa.binary(4))
    S["date32"]=pa.array([dt.date(2020,1,1),dt.date(1900,1,1),dt.date(9999,12,31),dt.date(1,1,1),None],pa.date32())
    S["date64"]=pa.array([dt.date(2020,1,1),dt.date(1970,1,1),None],pa.date64())
    D0=dt.datetime(2020,1,2,3,4,5,123456)
    for u,dig in (("s",0),("ms",3),("us",6),("ns",9)):
        S["ts_"+u]=pa.array([D0.replace(microsecond=(D0.microsecond//10**(6-dig)*10**(6-dig)) if dig<6 else D0.microsecond),dt.datetime(1970,1,1),dt.datetime(1960,6,7,8,9,10),None],pa.timestamp(u))
        S["tstz_"+u]=pa.array([D0,dt.datetime(1970,1,1),None],pa.timestamp(u,tz="UTC"))
    S["tstz_ny"]=pa.array([D0,None],pa.timestamp("us",tz="America/New_York"))
    S["tstz_plus5"]=pa.array([D0,None],pa.timestamp("us",tz="+05:30"))
    S["time32_s"]=pa.array([dt.time(1,2,3),dt.time(0,0,0),dt.time(23,59,59),None],pa.time32("s"))
    S["time32_ms"]=pa.array([dt.time(1,2,3,456000),None],pa.time32("ms"))
    S["time64_us"]=pa.array([dt.time(1,2,3,456789),dt.time(23,59,59,999999),None],pa.time64("us"))
    S["time64_ns"]=pa.array([dt.time(1,2,3,456789),None],pa.time64("ns"))
    S["dec_5_2"]=pa.array([Dc("123.45"),Dc("-0.01"),Dc("0.00"),None],pa.decimal128(5,2))
    S["dec_10_0"]=pa.array([Dc("1234567890"),Dc("-1"),None],pa.decimal128(10,0))
    S["dec_18_6"]=pa.array([Dc("123456789012.123456"),None],pa.decimal128(18,6))
    S["dec_28_10"]=pa.array([Dc("123456789012345678.1234567890"),Dc("0.0000000001"),None],pa.decimal128(28,10))
    S["dec_38_0"]=pa.array([Dc("12345678901234567890123456789012345678"),None],pa.decimal128(38,0))
    S["dec_38_38"]=pa.array([Dc("0.12345678901234567890123456789012345678"),None],pa.decimal128(38,38))
    S["dec_76_10"]=pa.array([Dc("123456789012345678901234567890123456789012345678901234567890.1234567890"),None],pa.decimal256(76,10))
    S["dur_s"]=pa.array([dt.timedelta(days=1,seconds=5),dt.timedelta(0),None],pa.duration("s"))
    S["dur_us"]=pa.array([dt.timedelta(days=1,seconds=5,microseconds=7),None],pa.duration("us"))
    S["list_int"]=pa.array([[1,2,3],[],None,[None,4]],pa.list_(pa.int32()))
    S["list_str"]=pa.array([["a","b"],[]],pa.list_(pa.string()))
    S["list_list"]=pa.array([[[1,2],[3]],[[]]],pa.list_(pa.list_(pa.int32())))
    S["struct"]=pa.array([{"a":1,"b":"x"},{"a":None,"b":"y"},None],pa.struct([("a",pa.int32()),("b",pa.string())]))
    S["struct_nested"]=pa.array([{"p":{"q":1,"r":[1,2]},"s":2.5},None],pa.struct([("p",pa.struct([("q",pa.int32()),("r",pa.list_(pa.int32()))])),("s",pa.float64())]))
    S["list_struct"]=pa.array([[{"a":1},{"a":2}],[]],pa.list_(pa.struct([("a",pa.int32())])))
    S["map"]=pa.array([[("k1",1),("k2",2)],[],None],pa.map_(pa.string(),pa.int32()))
    S["dict_str"]=pa.array(["x","y","x",None,"x"],pa.string()).dictionary_encode()
    S["dict_int"]=pa.array([1,2,1,None],pa.int32()).dictionary_encode()
    S["null_only"]=pa.array([None,None,None],pa.null())
    S["all_null_int"]=pa.array([None,None],pa.int32())
    S["all_null_str"]=pa.array([None,None],pa.string())
    S["half"]=pa.array([1.5,2.5,None],pa.float16())
    for k,v in S.items(): w("t_"+k,v)
    # nullable vs non nullable
    sch=pa.schema([pa.field("nn",pa.int32(),nullable=False),pa.field("nl",pa.int32(),nullable=True),pa.field("sn",pa.string(),nullable=False)])
    w("nullable",pa.table({"nn":[1,2],"nl":[1,None],"sn":["a","b"]},schema=sch))
    # zero rows, one row
    w("zero_rows",pa.table({"a":pa.array([],pa.int32()),"b":pa.array([],pa.string()),"c":pa.array([],pa.timestamp("us"))}))
    w("zero_cols",pa.table({}))
    w("one_row",pa.table({"a":[1],"b":["x"]}))
    # 100k
    w("rows100k",pa.table({"i":list(range(100000)),"f":[random.random() for _ in range(100000)],"s":["r%d"%i for i in range(100000)]}))
    # row groups
    t=pa.table({"i":list(range(25)),"s":["s%d"%i for i in range(25)]})
    w("rowgroups",t,row_group_size=7)
    # compressions
    t=pa.table({"i":list(range(1000)),"s":["abc%d"%(i%7) for i in range(1000)]})
    for c in ("snappy","gzip","zstd","none","brotli","lz4"):
        try: w("comp_"+c,t,compression=c)
        except Exception:
            pass
    # column names
    w("names_space",pa.table({"first name":[1],"Last  Name":[2],"  lead":[3],"trail  ":[4],"":[5]}))
    w("names_unicode",pa.table({"日本":[1],"café":[2],"a.b":[3],"a/b":[4],"x\"y":[5],"#hash":[6],"tab\tx":[7]}))
    w("names_dup",pa.Table.from_arrays([pa.array([1]),pa.array([2]),pa.array([3])],names=["a","a","A"]))
    w("names_nested",pa.table({"p":pa.array([{"x":1,"y":{"z":2}}]),"q.r":[3]}))
    w("names_case",pa.table({"b":[1],"A":[2],"a":[3]}))
    w("names_long",pa.table({"x"*300:[1]}))
    w("order",pa.table({"z":[1],"y":[2],"x":[3],"10":[4],"2":[5]}))
    # all-in-one
    w("all",pa.table({"i":S["int32"],"s":pa.array(["a","b","c","d"]),"d":pa.array([dt.date(2020,1,1)]*4,pa.date32()),"ts":pa.array([D0]*4,pa.timestamp("us",tz="UTC")),"dec":pa.array([Dc("1.10")]*4,pa.decimal128(5,2)),"l":pa.array([[1],[2],[3],[4]]),"st":pa.array([{"a":1}]*4)}))
    # metadata: custom key value
    t=pa.table({"a":[1,2]}).replace_schema_metadata({"mykey":"myval","other":"x"})
    w("kv_meta",t)
    # pandas-style meta
    pd.DataFrame({"a":[1,2],"b":["x","y"]},index=pd.Index([10,20],name="idx")).to_parquet(O+"pandas_idx.parquet")
    pd.DataFrame({"a":[1,2],"b":["x","y"]}).to_parquet(O+"pandas_plain.parquet")
    # bad files
    with open(O+"one_row.parquet", "rb") as source:
        head = source.read()[:60]
    with open(O+"corrupt.parquet", "wb") as target:
        target.write(head)
    with open(O+"all.parquet", "rb") as source:
        whole = source.read()
    with open(O+"corrupt2.parquet", "wb") as target:
        target.write(whole[:-8] + b"XXXXXXXX")
    with open(O+"text.parquet", "w", encoding="utf-8") as target:
        target.write("hello,world\n1,2\n")
    with open(O+"empty.parquet", "wb"):
        pass
    with open(O+"magic_only.parquet", "wb") as target:
        target.write(b"PAR1PAR1")
    # file without extension / upper ext
    shutil.copy(O+"one_row.parquet",O+"noext"); shutil.copy(O+"one_row.parquet",O+"UP.PARQUET")
    os.makedirs(O+"folder",exist_ok=True)
    shutil.copy(O+"one_row.parquet",O+"folder/p1.parquet"); shutil.copy(O+"rowgroups.parquet",O+"folder/p2.parquet")

    def w(n,arr,**kw): pq.write_table(pa.table({"c":arr}),O+n+".parquet",**kw)
    for p in (12,15,18,19,20,24,27,28,29,30,31,32,35,37):
        w(f"x_dec{p}_small",pa.array([Dc("12345"),Dc("-7"),None],pa.decimal128(p,0)))
        w(f"x_dec{p}_s2",pa.array([Dc("1.5"),Dc("-0.25"),None],pa.decimal128(p,2)))
    for p,s in ((28,28),(28,14),(29,29),(29,10),(30,15),(38,10),(38,20)):
        w(f"x_decps_{p}_{s}",pa.array([Dc("0."+"1234567890123456789012345678901234567890"[:s]) if s==p else Dc("1."+"1234567890123456789012345678901234567890"[:s]),Dc("0."+"0"*(s-1)+"1"),None],pa.decimal128(p,s)))
    w("x_dec_big28",pa.array([Dc("9999999999999999999999999999"),Dc("-9999999999999999999999999999"),None],pa.decimal128(28,0)))
    w("x_dec_big29",pa.array([Dc("79228162514264337593543950335"),Dc("79228162514264337593543950336"),Dc("99999999999999999999999999999"),None],pa.decimal128(29,0)))
    w("x_dec_big30",pa.array([Dc("123456789012345678901234567890"),None],pa.decimal128(30,0)))
    w("x_dec_neg",pa.array([Dc("-123.45"),Dc("0.01"),None],pa.decimal128(10,2)))
    w("x_dec_cent",pa.array([Dc("1.10"),Dc("100"),Dc("0.5")],pa.decimal128(10,3)))
    w("x_ts_ns_gran",pa.array([1_700_000_000_123456789,1,-1,None],pa.timestamp("ns")))
    w("x_ts_us_neg",pa.array([-1,-1_000_000,-62135596800_000_000,253402300799_999_999,None],pa.timestamp("us")))
    w("x_ts_s_range",pa.array([-62135596800,253402300799,None],pa.timestamp("s")))
    w("x_ts_s_over",pa.array([253402300800,-62135596801,None],pa.timestamp("s")))
    w("x_ts_ms_big",pa.array([10**15,None],pa.timestamp("ms")))
    w("x_date32_over",pa.array([3000000,-800000,None],pa.date32()))
    w("x_date64_time",pa.array([86400000*10+3600000,None],pa.date64()))
    w("x_time_ns_gran",pa.array([123456789,86399999999999,0,None],pa.time64("ns")))
    w("x_time_over",pa.array([86400_000_000,None],pa.time64("us")))
    w("x_int96",pa.array([dt.datetime(2020,1,2,3,4,5,123456),dt.datetime(1900,1,1),None],pa.timestamp("ns")),use_deprecated_int96_timestamps=True)
    w("x_f32_special",pa.array([float("nan"),float("inf"),1e-45,16777217.0,0.1,None],pa.float32()))
    w("x_f64_edge",pa.array([5e-324,1.7976931348623157e308,0.1+0.2,123456789012345678.0,1e22,-0.0,None],pa.float64()))
    w("x_int_mix",pa.array([2**53+1,-2**53-1,2**62,None],pa.int64()))
    w("x_dur_ms",pa.array([dt.timedelta(milliseconds=1500),None],pa.duration("ms")))
    w("x_dur_ns",pa.array([1500,None],pa.duration("ns")))
    w("x_utf8_edge",pa.array(["日本語","é","​","﻿ x","tab\there","quote\"s","back\\slash","#(lf)","\u0000z"],pa.string()))
    w("x_emoji",pa.array(["😀","a😀b"],pa.string()))
    w("x_ctrl",pa.array(["a\x01b","\x7f"," ","\r\n"],pa.string()))
    w("x_bin_big",pa.array([bytes(range(256))*4,b"\x00"],pa.binary()))
    w("x_list_null_elem",pa.array([[None],[None,None],[]],pa.list_(pa.string())))
    w("x_list_dec",pa.array([[Dc("1.5"),None]],pa.list_(pa.decimal128(5,2))))
    w("x_list_ts",pa.array([[dt.datetime(2020,1,1,tzinfo=dt.timezone.utc)]],pa.list_(pa.timestamp("us",tz="UTC"))))
    w("x_list_date",pa.array([[dt.date(2020,1,1)]],pa.list_(pa.date32())))
    w("x_struct_ts",pa.array([{"t":dt.datetime(2020,1,1),"d":Dc("1.5")}],pa.struct([("t",pa.timestamp("us")),("d",pa.decimal128(5,2))])))
    w("x_struct_empty_name",pa.array([{"":1,"a b":2}],pa.struct([("",pa.int32()),("a b",pa.int32())])))
    w("x_map_int",pa.array([[(1,"a"),(2,None)]],pa.map_(pa.int32(),pa.string())))
    w("x_map_nested",pa.array([[("a",[1,2])]],pa.map_(pa.string(),pa.list_(pa.int32()))))
    w("x_deep_struct",pa.array([{"a":{"b":{"c":{"d":{"e":1}}}}}]))
    w("x_fixed16",pa.array([bytes(16),None],pa.binary(16)))
    w("x_large_list",pa.array([[1,2],None],pa.large_list(pa.int32())))
    w("x_dict_ts",pa.array([dt.datetime(2020,1,1)]*3,pa.timestamp("us")).dictionary_encode())
    w("x_v1",pa.array([1,2,3]),version="1.0")
    w("x_v26",pa.array([1,2,3]),version="2.6")
    w("x_page_v2",pa.array(list(range(100))),data_page_version="2.0")
    w("x_nodict",pa.array(["a","b"]*50),use_dictionary=False)
    w("x_stats_off",pa.array([1,2,3]),write_statistics=False)

