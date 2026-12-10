"""FIX17: file reads the app refused but the engine answers like Power BI (CORP9 c9_004, c9_131, c9_199, c9_201 to c9_206,
c9_209, c9_216, c9_285 to c9_289, c9_286, c9_287; c9_271 and c9_272 stay refused, the engine refuses the BOM).

The expected tables are the saved Power BI answers (corpus9 pbi_chunks.json). The file bytes are the synthetic corpus9
files, embedded below. Tests never open a path on disk: the bytes are passed to evaluate_m_query as the chosen files.
"""
import pytest

from analytics_studio.m_query_source import (
    EXCEL_PATH_TEXT_NOTE,
    EXCEL_SHAPE_REFUSAL,
    FILE_SHAPE_REFUSAL,
    FOLDER_SHAPE_REFUSAL,
    PARQUET_SHAPE_REFUSAL,
    FileChoiceNeeded,
    evaluate_m_query,
    script_file_reads,
)
from analytics_studio.transformations import TransformationError


BANK_A_CSV = b'Date,Description,Debit,Credit,Balance\n2026-01-02,Gulf Star LLC payment,725.82,,9274.18\n2026-01-05,"Etisalat, monthly",1021.68,,8252.50\n2026-01-06,\xd8\xb1\xd9\x88\xd8\xa7\xd8\xaa\xd8\xa8 \xd9\x8a\xd9\x86\xd8\xa7\xd9\x8a\xd8\xb1,,3777.43,12029.93\n2026-01-09,Gulf Star LLC payment,1985.15,,10044.78\n2026-01-11,Cheque 000451,2785.48,,7259.30\n2026-01-12,Transfer to Al Noor Trading,,3132.89,10392.19\n2026-01-14,Emirates Tech INV-2026-0042,,783.40,11175.59\n2026-01-17,Cheque 000451,,352.85,11528.44\n2026-01-19,\xd8\xb1\xd9\x88\xd8\xa7\xd8\xaa\xd8\xa8 \xd9\x8a\xd9\x86\xd8\xa7\xd9\x8a\xd8\xb1,752.35,,10776.09\n2026-01-21,\xd8\xaf\xd9\x81\xd8\xb9\xd8\xa9 \xd9\x81\xd8\xa7\xd8\xaa\xd9\x88\xd8\xb1\xd8\xa9 \xd8\xb1\xd9\x82\xd9\x85 77,,3783.29,14559.38\n2026-01-22,Cheque 000451,,1392.09,15951.47\n2026-01-24,VAT 5% refund,1674.56,,14276.91\n2026-01-26,Bank charges,1771.68,,12505.23\n2026-01-28,\xd8\xaf\xd9\x81\xd8\xb9\xd8\xa9 \xd9\x81\xd8\xa7\xd8\xaa\xd9\x88\xd8\xb1\xd8\xa9 \xd8\xb1\xd9\x82\xd9\x85 77,2299.16,,10206.07\n2026-01-30,DEWA bill 1234-77,1199.92,,9006.15\n2026-02-01,VAT 5% refund,1000.00,,8006.15\n2026-02-03,Gulf Star LLC payment,379.03,,7627.12\n2026-02-06,VAT 5% refund,2944.42,,4682.70\n2026-02-08,VAT 5% refund,,1869.07,6551.77\n2026-02-09,Bank charges,,2313.08,8864.85\n2026-02-12,  Rent Marina  ,1098.23,,7766.62\n2026-02-13,Cheque 000451,2285.20,,5481.42\n2026-02-16,"Etisalat, monthly",2103.07,,3378.35\n2026-02-17,Transfer to Al Noor Trading,1144.92,,2233.43\n2026-02-20,DEWA bill 1234-77,1762.77,,470.66\n2026-02-22,"POS PURCHASE, CARREFOUR MOE",1700.45,,-1229.79\n2026-02-24,VAT 5% refund,3947.44,,-5177.23\n2026-02-26,Gulf Star LLC payment,,2326.01,-2851.22\n2026-02-27,Transfer to Al Noor Trading,2897.80,,-5749.02\n2026-03-01,Salary Jan 2026,1193.83,,-6942.85\n2026-03-04,"Etisalat, monthly",,1096.12,-5846.73\n2026-03-06,Salary Jan 2026,,1965.02,-3881.71\n2026-03-07,VAT 5% refund,,838.46,-3043.25\n2026-03-09,"Etisalat, monthly",2397.15,,-5440.40\n2026-03-11,\xd8\xb1\xd9\x88\xd8\xa7\xd8\xaa\xd8\xa8 \xd9\x8a\xd9\x86\xd8\xa7\xd9\x8a\xd8\xb1,,60.83,-5379.57\n2026-03-14,\xd8\xb1\xd9\x88\xd8\xa7\xd8\xaa\xd8\xa8 \xd9\x8a\xd9\x86\xd8\xa7\xd9\x8a\xd8\xb1,,3295.86,-2083.71\n'

FLAT_JSON = b'[\n {\n  "id": 1,\n  "name": "A",\n  "qty": 5,\n  "price": 1.5\n },\n {\n  "id": 2,\n  "name": "B",\n  "qty": "7",\n  "price": "2.25"\n },\n {\n  "id": 3,\n  "name": null,\n  "qty": 0\n },\n {\n  "id": "4",\n  "name": "D",\n  "price": 1000.0,\n  "extra": true\n },\n {\n  "id": 5,\n  "name": "E",\n  "qty": 3,\n  "price": 0.1\n },\n {\n  "name": "F",\n  "qty": 1.0,\n  "price": -2\n },\n {\n  "id": 7,\n  "name": "",\n  "qty": null,\n  "price": null\n },\n {\n  "id": 8,\n  "name": "H",\n  "qty": 123456789012345,\n  "price": 0.0015\n }\n]'

FLAT_BOM_JSON = b'\xef\xbb\xbf[\n {\n  "id": 1,\n  "name": "A",\n  "qty": 5,\n  "price": 1.5\n },\n {\n  "id": 2,\n  "name": "B",\n  "qty": "7",\n  "price": "2.25"\n },\n {\n  "id": 3,\n  "name": null,\n  "qty": 0\n },\n {\n  "id": "4",\n  "name": "D",\n  "price": 1000.0,\n  "extra": true\n },\n {\n  "id": 5,\n  "name": "E",\n  "qty": 3,\n  "price": 0.1\n },\n {\n  "name": "F",\n  "qty": 1.0,\n  "price": -2\n },\n {\n  "id": 7,\n  "name": "",\n  "qty": null,\n  "price": null\n },\n {\n  "id": 8,\n  "name": "H",\n  "qty": 123456789012345,\n  "price": 0.0015\n }\n]'

VENDORS_1252_CSV = b'Id,Name,City,Amount\n1,M\xfcller GmbH,M\xfcnchen,100.00\n2,Caf\xe9 Soci\xe9t\xe9,Paris,133.30\n3,Zo\xeb Ltd,Z\xfcrich,166.60\n4,Euro \x80 Traders,K\xf6ln,199.90\n5,P\xe2tisserie \xd1and\xfa,M\xe1laga,233.20\n6,Plain Co,Dubai,266.50\n7,M\xfcller GmbH,M\xfcnchen,299.80\n8,Caf\xe9 Soci\xe9t\xe9,Paris,333.10\n9,Zo\xeb Ltd,Z\xfcrich,366.40\n10,Euro \x80 Traders,K\xf6ln,399.70\n11,P\xe2tisserie \xd1and\xfa,M\xe1laga,433.00\n12,Plain Co,Dubai,466.30\n'

LINES_TXT = b'Invoice register 2026\n\nINV-001|Al Noor Trading|1500.50\nINV-002|Gulf Star LLC|2300\n  \nINV-003|\xd8\xb4\xd8\xb1\xd9\x83\xd8\xa9 \xd8\xa7\xd9\x84\xd9\x86\xd9\x88\xd8\xb1|99.9\n#comment line\nINV-004|Emirates, Tech|10\n\tindented\nINV-005|Desert Rose FZE|\nEND\n\n'

KV_TXT = b'name=Al Noor\ncity=Dubai\ntotal=1500.50\nempty=\nurl=http://x.y/?a=b&c=d\nnote=has = sign\n'

LOG_TXT = b'2026-01-01 10:00:01\tINFO\tmessage 0 from node-0\n2026-01-02 10:01:01\tWARN\tmessage 1 from node-1\n2026-01-03 10:02:01\tERROR\tmessage 2 from node-2\n2026-01-04 10:03:01\tINFO\tmessage 3 from node-3\n2026-01-05 10:04:01\tWARN\tmessage 4 from node-0\n2026-01-06 10:05:01\tERROR\tmessage 5 from node-1\n2026-01-07 10:06:01\tINFO\tmessage 6 from node-2\n2026-01-08 10:07:01\tWARN\tmessage 7 from node-3\n2026-01-09 10:08:01\tERROR\tmessage 8 from node-0\n2026-01-10 10:09:01\tINFO\tmessage 9 from node-1\n2026-01-11 10:10:01\tWARN\tmessage 10 from node-2\n2026-01-12 10:11:01\tERROR\tmessage 11 from node-3\n2026-01-13 10:12:01\tINFO\tmessage 12 from node-0\n2026-01-14 10:13:01\tWARN\tmessage 13 from node-1\n'

EXPECT_C9_004_CSV_NO_OPTIONS = (
    ['Date', 'Description', 'Debit', 'Credit', 'Balance'],
    [['2026-01-02', 'Gulf Star LLC payment', '725.82', '', '9274.18'], ['2026-01-05', 'Etisalat, monthly', '1021.68', '', '8252.50'], ['2026-01-06', 'رواتب يناير', '', '3777.43', '12029.93'], ['2026-01-09', 'Gulf Star LLC payment', '1985.15', '', '10044.78'], ['2026-01-11', 'Cheque 000451', '2785.48', '', '7259.30'], ['2026-01-12', 'Transfer to Al Noor Trading', '', '3132.89', '10392.19'], ['2026-01-14', 'Emirates Tech INV-2026-0042', '', '783.40', '11175.59'], ['2026-01-17', 'Cheque 000451', '', '352.85', '11528.44'], ['2026-01-19', 'رواتب يناير', '752.35', '', '10776.09'], ['2026-01-21', 'دفعة فاتورة رقم 77', '', '3783.29', '14559.38'], ['2026-01-22', 'Cheque 000451', '', '1392.09', '15951.47'], ['2026-01-24', 'VAT 5% refund', '1674.56', '', '14276.91'], ['2026-01-26', 'Bank charges', '1771.68', '', '12505.23'], ['2026-01-28', 'دفعة فاتورة رقم 77', '2299.16', '', '10206.07'], ['2026-01-30', 'DEWA bill 1234-77', '1199.92', '', '9006.15'], ['2026-02-01', 'VAT 5% refund', '1000.00', '', '8006.15'], ['2026-02-03', 'Gulf Star LLC payment', '379.03', '', '7627.12'], ['2026-02-06', 'VAT 5% refund', '2944.42', '', '4682.70'], ['2026-02-08', 'VAT 5% refund', '', '1869.07', '6551.77'], ['2026-02-09', 'Bank charges', '', '2313.08', '8864.85'], ['2026-02-12', '  Rent Marina  ', '1098.23', '', '7766.62'], ['2026-02-13', 'Cheque 000451', '2285.20', '', '5481.42'], ['2026-02-16', 'Etisalat, monthly', '2103.07', '', '3378.35'], ['2026-02-17', 'Transfer to Al Noor Trading', '1144.92', '', '2233.43'], ['2026-02-20', 'DEWA bill 1234-77', '1762.77', '', '470.66'], ['2026-02-22', 'POS PURCHASE, CARREFOUR MOE', '1700.45', '', '-1229.79'], ['2026-02-24', 'VAT 5% refund', '3947.44', '', '-5177.23'], ['2026-02-26', 'Gulf Star LLC payment', '', '2326.01', '-2851.22'], ['2026-02-27', 'Transfer to Al Noor Trading', '2897.80', '', '-5749.02'], ['2026-03-01', 'Salary Jan 2026', '1193.83', '', '-6942.85'], ['2026-03-04', 'Etisalat, monthly', '', '1096.12', '-5846.73'], ['2026-03-06', 'Salary Jan 2026', '', '1965.02', '-3881.71'], ['2026-03-07', 'VAT 5% refund', '', '838.46', '-3043.25'], ['2026-03-09', 'Etisalat, monthly', '2397.15', '', '-5440.40'], ['2026-03-11', 'رواتب يناير', '', '60.83', '-5379.57'], ['2026-03-14', 'رواتب يناير', '', '3295.86', '-2083.71']],
)

EXPECT_C9_131_LATIN1 = (
    ['Id', 'Name', 'City', 'Amount'],
    [['1', 'Müller GmbH', 'München', '100.00'], ['2', 'Café Société', 'Paris', '133.30'], ['3', 'Zoë Ltd', 'Zürich', '166.60'], ['4', 'Euro \x80 Traders', 'Köln', '199.90'], ['5', 'Pâtisserie Ñandú', 'Málaga', '233.20'], ['6', 'Plain Co', 'Dubai', '266.50'], ['7', 'Müller GmbH', 'München', '299.80'], ['8', 'Café Société', 'Paris', '333.10'], ['9', 'Zoë Ltd', 'Zürich', '366.40'], ['10', 'Euro \x80 Traders', 'Köln', '399.70'], ['11', 'Pâtisserie Ñandú', 'Málaga', '433.00'], ['12', 'Plain Co', 'Dubai', '466.30']],
)

EXPECT_C9_199_TILDE = (
    ['Column1'],
    [['Invoice register 2026'], [''], ['INV-001|Al Noor Trading|1500.50'], ['INV-002|Gulf Star LLC|2300'], ['  '], ['INV-003|شركة النور|99.9'], ['#comment line'], ['INV-004|Emirates, Tech|10'], ['\tindented'], ['INV-005|Desert Rose FZE|'], ['END'], ['']],
)

EXPECT_C9_209_EQUALS = (
    ['Column1', 'Column2'],
    [['name', 'Al Noor'], ['city', 'Dubai'], ['total', '1500.50'], ['empty', ''], ['url', 'http://x.y/?a'], ['note', 'has ']],
)

EXPECT_C9_201_LINES = (
    ['Column1'],
    [['Invoice register 2026'], [''], ['INV-001|Al Noor Trading|1500.50'], ['INV-002|Gulf Star LLC|2300'], ['  '], ['INV-003|شركة النور|99.9'], ['#comment line'], ['INV-004|Emirates, Tech|10'], ['\tindented'], ['INV-005|Desert Rose FZE|'], ['END'], ['']],
)

EXPECT_C9_202_LINES_SPLIT = (
    ['Inv', 'Customer', 'Amount'],
    [['INV-001', 'Al Noor Trading', '1500.50'], ['INV-002', 'Gulf Star LLC', '2300'], ['INV-003', 'شركة النور', '99.9'], ['INV-004', 'Emirates, Tech', '10'], ['INV-005', 'Desert Rose FZE', '']],
)

EXPECT_C9_203_TEXT_SPLIT = (
    ['Line'],
    [['Invoice register 2026'], [''], ['INV-001|Al Noor Trading|1500.50'], ['INV-002|Gulf Star LLC|2300'], ['  '], ['INV-003|شركة النور|99.9'], ['#comment line'], ['INV-004|Emirates, Tech|10'], ['\tindented'], ['INV-005|Desert Rose FZE|'], ['END'], [''], ['']],
)

EXPECT_C9_206_LINES_TRIM = (
    ['Column1'],
    [['Invoice register 2026'], ['INV-001|Al Noor Trading|1500.50'], ['INV-002|Gulf Star LLC|2300'], ['INV-003|شركة النور|99.9'], ['#comment line'], ['INV-004|Emirates, Tech|10'], ['indented'], ['INV-005|Desert Rose FZE|'], ['END']],
)

EXPECT_C9_216_LOG = (
    ['L'],
    [['2026-01-01 10:00:01 INFO message 0 from node-0'], ['2026-01-02 10:01:01 WARN message 1 from node-1'], ['2026-01-03 10:02:01 ERROR message 2 from node-2'], ['2026-01-04 10:03:01 INFO message 3 from node-3'], ['2026-01-05 10:04:01 WARN message 4 from node-0'], ['2026-01-06 10:05:01 ERROR message 5 from node-1'], ['2026-01-07 10:06:01 INFO message 6 from node-2'], ['2026-01-08 10:07:01 WARN message 7 from node-3'], ['2026-01-09 10:08:01 ERROR message 8 from node-0'], ['2026-01-10 10:09:01 INFO message 9 from node-1'], ['2026-01-11 10:10:01 WARN message 10 from node-2'], ['2026-01-12 10:11:01 ERROR message 11 from node-3'], ['2026-01-13 10:12:01 INFO message 12 from node-0'], ['2026-01-14 10:13:01 WARN message 13 from node-1']],
)

EXPECT_C9_285_JSON_TEXT = (
    ['id', 'name'],
    [[1, 'A'], [2, 'B'], [3, None], ['4', 'D'], [5, 'E'], [None, 'F'], [7, ''], [8, 'H']],
)

EXPECT_C9_286_JSON_NAME = (
    ['id', 'name'],
    [[1, 'A'], [2, 'B'], [3, None], ['4', 'D'], [5, 'E'], [None, 'F'], [7, ''], [8, 'H']],
)

EXPECT_C9_287_CSV_NAME = (
    ['Date', 'Description', 'Debit', 'Credit', 'Balance'],
    [['2026-01-02', 'Gulf Star LLC payment', '725.82', '', '9274.18'], ['2026-01-05', 'Etisalat, monthly', '1021.68', '', '8252.50'], ['2026-01-06', 'رواتب يناير', '', '3777.43', '12029.93'], ['2026-01-09', 'Gulf Star LLC payment', '1985.15', '', '10044.78'], ['2026-01-11', 'Cheque 000451', '2785.48', '', '7259.30'], ['2026-01-12', 'Transfer to Al Noor Trading', '', '3132.89', '10392.19'], ['2026-01-14', 'Emirates Tech INV-2026-0042', '', '783.40', '11175.59'], ['2026-01-17', 'Cheque 000451', '', '352.85', '11528.44'], ['2026-01-19', 'رواتب يناير', '752.35', '', '10776.09'], ['2026-01-21', 'دفعة فاتورة رقم 77', '', '3783.29', '14559.38'], ['2026-01-22', 'Cheque 000451', '', '1392.09', '15951.47'], ['2026-01-24', 'VAT 5% refund', '1674.56', '', '14276.91'], ['2026-01-26', 'Bank charges', '1771.68', '', '12505.23'], ['2026-01-28', 'دفعة فاتورة رقم 77', '2299.16', '', '10206.07'], ['2026-01-30', 'DEWA bill 1234-77', '1199.92', '', '9006.15'], ['2026-02-01', 'VAT 5% refund', '1000.00', '', '8006.15'], ['2026-02-03', 'Gulf Star LLC payment', '379.03', '', '7627.12'], ['2026-02-06', 'VAT 5% refund', '2944.42', '', '4682.70'], ['2026-02-08', 'VAT 5% refund', '', '1869.07', '6551.77'], ['2026-02-09', 'Bank charges', '', '2313.08', '8864.85'], ['2026-02-12', '  Rent Marina  ', '1098.23', '', '7766.62'], ['2026-02-13', 'Cheque 000451', '2285.20', '', '5481.42'], ['2026-02-16', 'Etisalat, monthly', '2103.07', '', '3378.35'], ['2026-02-17', 'Transfer to Al Noor Trading', '1144.92', '', '2233.43'], ['2026-02-20', 'DEWA bill 1234-77', '1762.77', '', '470.66'], ['2026-02-22', 'POS PURCHASE, CARREFOUR MOE', '1700.45', '', '-1229.79'], ['2026-02-24', 'VAT 5% refund', '3947.44', '', '-5177.23'], ['2026-02-26', 'Gulf Star LLC payment', '', '2326.01', '-2851.22'], ['2026-02-27', 'Transfer to Al Noor Trading', '2897.80', '', '-5749.02'], ['2026-03-01', 'Salary Jan 2026', '1193.83', '', '-6942.85'], ['2026-03-04', 'Etisalat, monthly', '', '1096.12', '-5846.73'], ['2026-03-06', 'Salary Jan 2026', '', '1965.02', '-3881.71'], ['2026-03-07', 'VAT 5% refund', '', '838.46', '-3043.25'], ['2026-03-09', 'Etisalat, monthly', '2397.15', '', '-5440.40'], ['2026-03-11', 'رواتب يناير', '', '60.83', '-5379.57'], ['2026-03-14', 'رواتب يناير', '', '3295.86', '-2083.71']],
)

EXPECT_C9_288_CSV_BINARY_BUFFER = (
    ['Date', 'Description', 'Debit', 'Credit', 'Balance'],
    [['2026-01-02', 'Gulf Star LLC payment', '725.82', '', '9274.18'], ['2026-01-05', 'Etisalat, monthly', '1021.68', '', '8252.50'], ['2026-01-06', 'رواتب يناير', '', '3777.43', '12029.93'], ['2026-01-09', 'Gulf Star LLC payment', '1985.15', '', '10044.78'], ['2026-01-11', 'Cheque 000451', '2785.48', '', '7259.30'], ['2026-01-12', 'Transfer to Al Noor Trading', '', '3132.89', '10392.19'], ['2026-01-14', 'Emirates Tech INV-2026-0042', '', '783.40', '11175.59'], ['2026-01-17', 'Cheque 000451', '', '352.85', '11528.44'], ['2026-01-19', 'رواتب يناير', '752.35', '', '10776.09'], ['2026-01-21', 'دفعة فاتورة رقم 77', '', '3783.29', '14559.38'], ['2026-01-22', 'Cheque 000451', '', '1392.09', '15951.47'], ['2026-01-24', 'VAT 5% refund', '1674.56', '', '14276.91'], ['2026-01-26', 'Bank charges', '1771.68', '', '12505.23'], ['2026-01-28', 'دفعة فاتورة رقم 77', '2299.16', '', '10206.07'], ['2026-01-30', 'DEWA bill 1234-77', '1199.92', '', '9006.15'], ['2026-02-01', 'VAT 5% refund', '1000.00', '', '8006.15'], ['2026-02-03', 'Gulf Star LLC payment', '379.03', '', '7627.12'], ['2026-02-06', 'VAT 5% refund', '2944.42', '', '4682.70'], ['2026-02-08', 'VAT 5% refund', '', '1869.07', '6551.77'], ['2026-02-09', 'Bank charges', '', '2313.08', '8864.85'], ['2026-02-12', '  Rent Marina  ', '1098.23', '', '7766.62'], ['2026-02-13', 'Cheque 000451', '2285.20', '', '5481.42'], ['2026-02-16', 'Etisalat, monthly', '2103.07', '', '3378.35'], ['2026-02-17', 'Transfer to Al Noor Trading', '1144.92', '', '2233.43'], ['2026-02-20', 'DEWA bill 1234-77', '1762.77', '', '470.66'], ['2026-02-22', 'POS PURCHASE, CARREFOUR MOE', '1700.45', '', '-1229.79'], ['2026-02-24', 'VAT 5% refund', '3947.44', '', '-5177.23'], ['2026-02-26', 'Gulf Star LLC payment', '', '2326.01', '-2851.22'], ['2026-02-27', 'Transfer to Al Noor Trading', '2897.80', '', '-5749.02'], ['2026-03-01', 'Salary Jan 2026', '1193.83', '', '-6942.85'], ['2026-03-04', 'Etisalat, monthly', '', '1096.12', '-5846.73'], ['2026-03-06', 'Salary Jan 2026', '', '1965.02', '-3881.71'], ['2026-03-07', 'VAT 5% refund', '', '838.46', '-3043.25'], ['2026-03-09', 'Etisalat, monthly', '2397.15', '', '-5440.40'], ['2026-03-11', 'رواتب يناير', '', '60.83', '-5379.57'], ['2026-03-14', 'رواتب يناير', '', '3295.86', '-2083.71']],
)

EXPECT_C9_289_TEXT_CSV = (
    ['Date', 'Desc', 'Debit', 'Credit', 'Bal'],
    [['Date', 'Description', 'Debit', 'Credit', 'Balance'], ['2026-01-02', 'Gulf Star LLC payment', '725.82', '', '9274.18'], ['2026-01-05', 'Etisalat, monthly', '1021.68', '', '8252.50'], ['2026-01-06', 'رواتب يناير', '', '3777.43', '12029.93'], ['2026-01-09', 'Gulf Star LLC payment', '1985.15', '', '10044.78'], ['2026-01-11', 'Cheque 000451', '2785.48', '', '7259.30'], ['2026-01-12', 'Transfer to Al Noor Trading', '', '3132.89', '10392.19'], ['2026-01-14', 'Emirates Tech INV-2026-0042', '', '783.40', '11175.59'], ['2026-01-17', 'Cheque 000451', '', '352.85', '11528.44'], ['2026-01-19', 'رواتب يناير', '752.35', '', '10776.09'], ['2026-01-21', 'دفعة فاتورة رقم 77', '', '3783.29', '14559.38'], ['2026-01-22', 'Cheque 000451', '', '1392.09', '15951.47'], ['2026-01-24', 'VAT 5% refund', '1674.56', '', '14276.91'], ['2026-01-26', 'Bank charges', '1771.68', '', '12505.23'], ['2026-01-28', 'دفعة فاتورة رقم 77', '2299.16', '', '10206.07'], ['2026-01-30', 'DEWA bill 1234-77', '1199.92', '', '9006.15'], ['2026-02-01', 'VAT 5% refund', '1000.00', '', '8006.15'], ['2026-02-03', 'Gulf Star LLC payment', '379.03', '', '7627.12'], ['2026-02-06', 'VAT 5% refund', '2944.42', '', '4682.70'], ['2026-02-08', 'VAT 5% refund', '', '1869.07', '6551.77'], ['2026-02-09', 'Bank charges', '', '2313.08', '8864.85'], ['2026-02-12', '  Rent Marina  ', '1098.23', '', '7766.62'], ['2026-02-13', 'Cheque 000451', '2285.20', '', '5481.42'], ['2026-02-16', 'Etisalat, monthly', '2103.07', '', '3378.35'], ['2026-02-17', 'Transfer to Al Noor Trading', '1144.92', '', '2233.43'], ['2026-02-20', 'DEWA bill 1234-77', '1762.77', '', '470.66'], ['2026-02-22', 'POS PURCHASE, CARREFOUR MOE', '1700.45', '', '-1229.79'], ['2026-02-24', 'VAT 5% refund', '3947.44', '', '-5177.23'], ['2026-02-26', 'Gulf Star LLC payment', '', '2326.01', '-2851.22'], ['2026-02-27', 'Transfer to Al Noor Trading', '2897.80', '', '-5749.02'], ['2026-03-01', 'Salary Jan 2026', '1193.83', '', '-6942.85'], ['2026-03-04', 'Etisalat, monthly', '', '1096.12', '-5846.73'], ['2026-03-06', 'Salary Jan 2026', '', '1965.02', '-3881.71'], ['2026-03-07', 'VAT 5% refund', '', '838.46', '-3043.25'], ['2026-03-09', 'Etisalat, monthly', '2397.15', '', '-5440.40'], ['2026-03-11', 'رواتب يناير', '', '60.83', '-5379.57'], ['2026-03-14', 'رواتب يناير', '', '3295.86', '-2083.71'], ['', None, None, None, None]],
)


# The M scripts of the corpus, with the file path written as a literal in the script (or bound to a name).
UNC_JSON = r"\\Mac\Home\fix17\flat.json"
WIN_JSON = "C:\\x\\flat.json"
WIN_CSV = "C:\\x\\bank_a.csv"
UNC_CSV = r"\\Mac\Home\fix17\bank_a.csv"
UNC_LINES = r"\\Mac\Home\fix17\lines.txt"
UNC_KV = r"\\Mac\Home\fix17\kv.txt"
UNC_LOG = r"\\Mac\Home\fix17\log.txt"
UNC_VENDORS = r"\\Mac\Home\fix17\vendors_1252.csv"
UNC_BOM = r"\\Mac\Home\fix17\flat_bom.json"


def _run(script: str, files: dict):
    return evaluate_m_query(script, "src", "Q", files=files)


def _table_of(candidate) -> tuple[list, list]:
    headers = list(candidate.headers)
    return headers, [[row[h] for h in headers] for row in candidate.rows]


def _assert_table(candidate, expected):
    headers, rows = _table_of(candidate)
    assert headers == expected[0]
    assert rows == expected[1]


# 1. (c9_286) a JSON path held in a name, bound to a text literal in the same let
def test_name_bound_json_path_answers_like_power_bi():
    script = (
        f'let\n    Path = "{WIN_JSON}",\n    Source = Json.Document(File.Contents(Path)),\n'
        '    T = Table.FromRecords(Source, {"id", "name"}, MissingField.UseNull)\nin\n    T'
    )
    _assert_table(_run(script, {WIN_JSON: FLAT_JSON}), EXPECT_C9_286_JSON_NAME)


# 1. (c9_287) a CSV path held in a name, with the options record and the same name read twice
def test_name_bound_csv_path_with_options_answers_like_power_bi():
    script = (
        f'let\n    Path = "{WIN_CSV}",\n    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, '
        'Encoding=65001, QuoteStyle=QuoteStyle.Csv]),\n'
        '    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars=true])\nin\n    #"Promoted Headers"'
    )
    _assert_table(_run(script, {WIN_CSV: BANK_A_CSV}), EXPECT_C9_287_CSV_NAME)


# 1. the same name read by two calls: both reads take the one literal path
def test_one_name_read_twice_uses_the_one_literal_path():
    script = (
        f'let\n    Path = "{UNC_CSV}",\n    A = Csv.Document(File.Contents(Path)),\n'
        '    B = Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001]),\n'
        '    #"Promoted Headers" = Table.PromoteHeaders(B, [PromoteAllScalars=true])\nin\n    #"Promoted Headers"'
    )
    assert script_file_reads(script) == {UNC_CSV: "csv"}
    _assert_table(_run(script, {UNC_CSV: BANK_A_CSV}), EXPECT_C9_287_CSV_NAME)


# 1. the file choice prompt shows the literal path text, and a name never chosen by its literal is a prompt
def test_file_choice_shows_the_literal_path_text():
    script = f'let\n    Path = "{WIN_JSON}",\n    Source = Json.Document(File.Contents(Path))\nin\n    Source'
    with pytest.raises(FileChoiceNeeded) as caught:
        _run(script, {})
    assert caught.value.script_paths == (WIN_JSON,)
    assert WIN_JSON in str(caught.value)


def test_name_bound_excel_and_folder_paths_are_read_by_literal_text():
    excel = 'let\n    P = "C:\\x\\book.xlsx",\n    S = Excel.Workbook(File.Contents(P))\nin\n    S'
    folder = 'let\n    P = "C:\\x\\sub",\n    S = Folder.Files(P)\nin\n    S'
    assert script_file_reads(excel) == {"C:\\x\\book.xlsx": "excel"}
    assert script_file_reads(folder) == {"C:\\x\\sub": "folder"}


# 2. (c9_004) Csv.Document with no options record: the engine defaults (comma, headers as first row)
def test_csv_without_options_record_answers_like_power_bi():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_CSV}")),\n    #"Promoted Headers" = Table.PromoteHeaders(Source)\nin\n    #"Promoted Headers"'
    _assert_table(_run(script, {UNC_CSV: BANK_A_CSV}), EXPECT_C9_004_CSV_NO_OPTIONS)


# 3. (c9_199) delimiter "~" and (c9_209) delimiter "="
def test_tilde_delimiter_answers_like_power_bi():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_LINES}"), [Delimiter="~", Columns=1, Encoding=65001, QuoteStyle=QuoteStyle.None])\nin\n    Source'
    _assert_table(_run(script, {UNC_LINES: LINES_TXT}), EXPECT_C9_199_TILDE)


def test_equals_delimiter_answers_like_power_bi():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_KV}"),[Delimiter="=", Columns=2, Encoding=65001, QuoteStyle=QuoteStyle.None])\nin\n    Source'
    _assert_table(_run(script, {UNC_KV: KV_TXT}), EXPECT_C9_209_EQUALS)


# 4. (c9_131) encoding 28591 (Latin-1)
def test_latin1_encoding_28591_answers_like_power_bi():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_VENDORS}"),[Delimiter=",", Columns=4, Encoding=28591, QuoteStyle=QuoteStyle.Csv]),\n    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars=true])\nin\n    #"Promoted Headers"'
    _assert_table(_run(script, {UNC_VENDORS: VENDORS_1252_CSV}), EXPECT_C9_131_LATIN1)


# 5. text-file reads: Lines.FromBinary (c9_201, c9_202, c9_206), Text.FromBinary (c9_203, c9_289),
#    Binary.Buffer inside Csv.Document (c9_288), Text.FromBinary inside Json.Document (c9_285), Lines.FromBinary (c9_216)
def test_lines_from_binary_answers_like_power_bi():
    script = f'let\n    Source = Lines.FromBinary(File.Contents("{UNC_LINES}"), null, null, 65001),\n    T = Table.FromList(Source, Splitter.SplitByNothing(), null, null, ExtraValues.Error)\nin\n    T'
    _assert_table(_run(script, {UNC_LINES: LINES_TXT}), EXPECT_C9_201_LINES)


def test_lines_from_binary_with_split_and_trim_answers_like_power_bi():
    split = f'let\n    Source = Lines.FromBinary(File.Contents("{UNC_LINES}"), null, null, 65001),\n    Kept = List.Select(Source, each Text.Contains(_, "|")),\n    T = Table.FromList(Kept, Splitter.SplitTextByDelimiter("|"), {{"Inv", "Customer", "Amount"}})\nin\n    T'
    _assert_table(_run(split, {UNC_LINES: LINES_TXT}), EXPECT_C9_202_LINES_SPLIT)
    trim = f'let\n    Source = Lines.FromBinary(File.Contents("{UNC_LINES}"), null, null, 65001),\n    N = List.Transform(Source, Text.Trim),\n    K = List.Select(N, each _ <> ""),\n    T = Table.FromList(K, Splitter.SplitByNothing())\nin\n    T'
    _assert_table(_run(trim, {UNC_LINES: LINES_TXT}), EXPECT_C9_206_LINES_TRIM)


def test_text_from_binary_answers_like_power_bi():
    script = f'let\n    Source = Text.FromBinary(File.Contents("{UNC_LINES}"), 65001),\n    L = Text.Split(Source, "#(lf)"),\n    T = Table.FromList(L, Splitter.SplitByNothing(), {{"Line"}})\nin\n    T'
    _assert_table(_run(script, {UNC_LINES: LINES_TXT}), EXPECT_C9_203_TEXT_SPLIT)
    csv_lines = f'let\n    Source = Text.FromBinary(File.Contents("{UNC_CSV}"), 65001),\n    L = Text.Split(Source, "#(lf)"),\n    T = Table.FromList(L, Splitter.SplitTextByDelimiter(","), {{"Date", "Desc", "Debit", "Credit", "Bal"}})\nin\n    T'
    _assert_table(_run(csv_lines, {UNC_CSV: BANK_A_CSV}), EXPECT_C9_289_TEXT_CSV)


def test_lines_from_binary_with_replace_answers_like_power_bi():
    script = f'let\n    Source = Lines.FromBinary(File.Contents("{UNC_LOG}"), null, null, 65001),\n    T = Table.FromList(Source, Splitter.SplitByNothing(), {{"L"}}),\n    R = Table.ReplaceValue(T, "#(tab)", " ", Replacer.ReplaceText, {{"L"}})\nin\n    R'
    _assert_table(_run(script, {UNC_LOG: LOG_TXT}), EXPECT_C9_216_LOG)


def test_binary_buffer_inside_csv_document_answers_like_power_bi():
    script = f'let\n    Source = Csv.Document(Binary.Buffer(File.Contents("{UNC_CSV}")), [Delimiter=",", Columns=5, Encoding=65001]),\n    #"Promoted Headers" = Table.PromoteHeaders(Source, [PromoteAllScalars=true])\nin\n    #"Promoted Headers"'
    _assert_table(_run(script, {UNC_CSV: BANK_A_CSV}), EXPECT_C9_288_CSV_BINARY_BUFFER)


def test_text_from_binary_inside_json_document_answers_like_power_bi():
    script = f'let\n    Source = Json.Document(Text.FromBinary(File.Contents("{UNC_JSON}"), 65001)),\n    T = Table.FromRecords(Source, {{"id", "name"}}, MissingField.UseNull)\nin\n    T'
    _assert_table(_run(script, {UNC_JSON: FLAT_JSON}), EXPECT_C9_285_JSON_TEXT)


@pytest.mark.parametrize("script", [
    'let\n    B = Binary.Buffer(File.Contents("{p}"))\nin\n    Binary.Length(B)',
    'let\n    Source = Lines.FromBinary(File.Contents("{p}"), null, null, 65001)\nin\n    Source',
])
def test_binary_length_and_list_results_pass_the_file_route(script):
    """c9_205 (a number) and c9_204 (a list): the engine matches Power BI; the app gives its own non-table refusal."""
    with pytest.raises(TransformationError) as caught:
        _run(script.format(p=UNC_LINES), {UNC_LINES: LINES_TXT})
    assert "must return a table" in str(caught.value)


# 6. (c9_271, c9_272) a UTF-8 BOM: Power BI reads it (FIX25, measured 2026-12-10); the app reads the file
def test_json_with_bom_is_read():
    script = f'let\n    Source = Json.Document(File.Contents("{UNC_BOM}")),\n    T = Table.FromRecords(Source)\nin\n    T'
    candidate = _run(script, {UNC_BOM: FLAT_BOM_JSON})
    plain = _run(script.replace(UNC_BOM, UNC_LINES), {UNC_LINES: FLAT_JSON})  # the same records without the mark
    assert candidate.headers == plain.headers and candidate.rows == plain.rows


# Refusals that stay: concatenated path, non-literal name, delimiter ":", encoding 1251, shadowed or reassigned names
def test_concatenated_path_stays_refused():
    script = 'let\n    Source = Csv.Document(File.Contents("C:\\x\\" & "bank_a.csv"), [Delimiter=",", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {"C:\\x\\bank_a.csv": BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_name_bound_to_concatenation_stays_refused():
    script = 'let\n    Path = "C:\\x\\" & "bank_a.csv",\n    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {"C:\\x\\bank_a.csv": BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_name_bound_to_a_function_result_stays_refused():
    script = 'let\n    Path = Text.Lower("C:\\x\\bank_a.csv"),\n    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {"C:\\x\\bank_a.csv": BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_delimiter_colon_stays_refused():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_CSV}"), [Delimiter=":", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {UNC_CSV: BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_encoding_1251_stays_refused():
    script = f'let\n    Source = Csv.Document(File.Contents("{UNC_VENDORS}"), [Delimiter=",", Columns=4, Encoding=1251])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {UNC_VENDORS: VENDORS_1252_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_name_bound_twice_stays_refused():
    script = f'let\n    Path = "{WIN_CSV}",\n    Path = "C:\\x\\other.csv",\n    Source = Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError):
        _run(script, {WIN_CSV: BANK_A_CSV})


def test_name_shadowed_by_a_function_parameter_stays_refused():
    script = f'let\n    Path = "{WIN_CSV}",\n    Read = (Path) => Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001]),\n    Source = Read("C:\\x\\other.csv")\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {WIN_CSV: BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


def test_name_rebound_in_a_nested_let_stays_refused():
    script = f'let\n    Path = "{WIN_CSV}",\n    Source = let Path = "C:\\x\\other.csv" in Csv.Document(File.Contents(Path), [Delimiter=",", Columns=5, Encoding=65001])\nin\n    Source'
    with pytest.raises(TransformationError) as caught:
        _run(script, {WIN_CSV: BANK_A_CSV})
    assert str(caught.value) == FILE_SHAPE_REFUSAL


# 3. Literal names for Excel.Workbook, Parquet.Document and Folder.Files / Folder.Contents: the same result as the inline
#    literal, and a name bound to a concatenation or to a parameter still refuses (the existing text)
def _same_table(named: str, inline: str, files: dict) -> None:
    a = _run(named, files)
    b = _run(inline, files)
    assert _table_of(a) == _table_of(b)
    assert a.headers and a.rows


def test_excel_name_bound_path_equals_the_inline_literal(tmp_path):
    from openpyxl import Workbook

    book = tmp_path / "book.xlsx"
    wb = Workbook()
    wb.active.append(["Code", "Amount"])
    wb.active.append(["A", 1])
    wb.save(book)
    path = str(book)
    data = {path: book.read_bytes()}
    named = f'let P = "{path}", S = Excel.Workbook(File.Contents(P), null, true) in S'
    inline = f'let S = Excel.Workbook(File.Contents("{path}"), null, true) in S'
    assert script_file_reads(named) == {path: "excel"}
    assert script_file_reads(named) == script_file_reads(inline)
    _same_table(
        f'let P = "{path}", S = Excel.Workbook(File.Contents(P), null, true){{0}}[Data] in S',
        f'let S = Excel.Workbook(File.Contents("{path}"), null, true){{0}}[Data] in S',
        data)


def test_parquet_name_bound_path_equals_the_inline_literal(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    file_ = tmp_path / "t.parquet"
    pq.write_table(pa.table({"id": [1, 2], "name": ["A", "B"]}), file_)
    path = str(file_)
    data = {path: file_.read_bytes()}
    named = f'let P = "{path}", S = Parquet.Document(File.Contents(P)) in S'
    inline = f'let S = Parquet.Document(File.Contents("{path}")) in S'
    assert script_file_reads(named) == {path: "parquet"}
    _same_table(named, inline, data)


def test_folder_name_bound_path_equals_the_inline_literal(tmp_path):
    (tmp_path / "a.csv").write_bytes(b"x\n1\n")
    folder = "C:\\data\\sub"  # the script's own folder text; the chosen real folder is tmp_path
    data = {folder: str(tmp_path)}
    named = f'let P = "{folder}", S = Table.SelectColumns(Folder.Files(P), {{"Name"}}) in S'
    inline = f'let S = Table.SelectColumns(Folder.Files("{folder}"), {{"Name"}}) in S'
    assert script_file_reads(named) == {folder: "folder"}
    _same_table(named, inline, data)


@pytest.mark.parametrize("script, expected", [
    ('let P = "C:\\x\\" & "book.xlsx", S = Excel.Workbook(File.Contents(P)) in S',
     f"{EXCEL_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}"),
    ('let F = (P) => Excel.Workbook(File.Contents(P)), S = F("C:\\x\\book.xlsx") in S',
     f"{EXCEL_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}"),
    ('let P = "C:\\x\\" & "t.parquet", S = Parquet.Document(File.Contents(P)) in S',
     f"{PARQUET_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}"),
    ('let F = (P) => Parquet.Document(File.Contents(P)), S = F("C:\\x\\t.parquet") in S',
     f"{PARQUET_SHAPE_REFUSAL} {EXCEL_PATH_TEXT_NOTE}"),
    ('let P = "C:\\x" & "\\sub", S = Folder.Files(P) in S', FOLDER_SHAPE_REFUSAL),
    ('let F = (P) => Folder.Files(P), S = F("C:\\x\\sub") in S', FOLDER_SHAPE_REFUSAL),
])
def test_name_bound_to_concatenation_or_parameter_stays_refused(script, expected):
    with pytest.raises(TransformationError) as caught:
        script_file_reads(script)
    assert str(caught.value) == expected


# Binders: a name is a literal path only when one let binding and no other binder (record field, parameter) binds it.
# A record field read ([P] or x[P]) is not a binder.
def test_record_field_shadowing_a_let_name_refuses_without_a_prompt():
    script = (
        'let P = "a.csv", S = [P = "b.csv", T = Csv.Document(File.Contents(P), [Delimiter=","])][T] in S'
    )
    with pytest.raises(TransformationError) as caught:
        script_file_reads(script)
    assert str(caught.value) == FILE_SHAPE_REFUSAL
    with pytest.raises(TransformationError) as caught:
        _run(script, {})
    assert not isinstance(caught.value, FileChoiceNeeded)
    assert "a.csv" not in str(caught.value)


def test_record_field_shadowing_with_a_second_literal_read_refuses_without_a_prompt():
    script = (
        'let P = "a.csv", S = [P = "b.csv", T = Csv.Document(File.Contents(P), [Delimiter=","])][T], '
        'U = Csv.Document(File.Contents("b.csv"), [Delimiter=","]) in S'
    )
    with pytest.raises(TransformationError) as caught:
        script_file_reads(script)
    assert str(caught.value) == FILE_SHAPE_REFUSAL
    with pytest.raises(TransformationError) as caught:
        _run(script, {})
    assert not isinstance(caught.value, FileChoiceNeeded)


def test_name_also_read_as_a_record_field_still_works():
    script = (
        f'let P = "{WIN_CSV}", Rec = [Z = 1], V = Rec[P], S = Table.PromoteHeaders(Csv.Document(File.Contents(P), '
        '[Delimiter=",", Columns=5, Encoding=65001]), [PromoteAllScalars=true]), W = [Q = 2][Q] in S'
    )
    assert script_file_reads(script) == {WIN_CSV: "csv"}
    _assert_table(_run(script, {WIN_CSV: BANK_A_CSV}), EXPECT_C9_287_CSV_NAME)
