"""Measured standard-format patterns per culture (FIX3c1 port): the custom pattern each standard letter
d D f F g G m M y Y t T expands to. Order of each tuple: LETTERS in culture_data.py.
"""

LETTERS = "dDfFgGmMyYtT"

STANDARD = {
    "ar-sa": (
            'dd/MM/yy', 'dd/MMMM/yyyy', 'dd/MMMM/yyyy hh:mm tt', 'dd/MMMM/yyyy hh:mm:ss tt',
            'dd/MM/yy hh:mm tt', 'dd/MM/yy hh:mm:ss tt', 'dd MMMM', 'dd MMMM', 'MMMM, yyyy', 'MMMM, yyyy',
            'hh:mm tt', 'hh:mm:ss tt',
        ),
    "de-de": (
            'dd.MM.yyyy', 'dddd, d. MMMM yyyy', 'dddd, d. MMMM yyyy HH:mm', 'dddd, d. MMMM yyyy HH:mm:ss',
            'dd.MM.yyyy HH:mm', 'dd.MM.yyyy HH:mm:ss', 'd. MMMM', 'd. MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "en-gb": (
            'dd/MM/yyyy', 'dd MMMM yyyy', 'dd MMMM yyyy HH:mm', 'dd MMMM yyyy HH:mm:ss', 'dd/MM/yyyy HH:mm',
            'dd/MM/yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm', 'HH:mm:ss',
        ),
    "en-us": (
            'M/d/yyyy', 'dddd, MMMM d, yyyy', 'dddd, MMMM d, yyyy h:mm tt', 'dddd, MMMM d, yyyy h:mm:ss tt',
            'M/d/yyyy h:mm tt', 'M/d/yyyy h:mm:ss tt', 'MMMM d', 'MMMM d', 'MMMM yyyy', 'MMMM yyyy', 'h:mm tt',
            'h:mm:ss tt',
        ),
    "es-es": (
            'dd/MM/yyyy', 'dddd, d \\d\\e MMMM \\d\\e yyyy', 'dddd, d \\d\\e MMMM \\d\\e yyyy H:mm',
            'dddd, d \\d\\e MMMM \\d\\e yyyy H:mm:ss', 'dd/MM/yyyy H:mm', 'dd/MM/yyyy H:mm:ss',
            'd \\d\\e MMMM', 'd \\d\\e MMMM', 'MMMM \\d\\e yyyy', 'MMMM \\d\\e yyyy', 'H:mm', 'H:mm:ss',
        ),
    "fr-fr": (
            'dd/MM/yyyy', 'dddd d MMMM yyyy', 'dddd d MMMM yyyy HH:mm', 'dddd d MMMM yyyy HH:mm:ss',
            'dd/MM/yyyy HH:mm', 'dd/MM/yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "hi-in": (
            'dd-MM-yyyy', 'dd MMMM yyyy', 'dd MMMM yyyy HH:mm', 'dd MMMM yyyy HH:mm:ss', 'dd-MM-yyyy HH:mm',
            'dd-MM-yyyy HH:mm:ss', 'dd MMMM', 'dd MMMM', 'MMMM, yyyy', 'MMMM, yyyy', 'HH:mm', 'HH:mm:ss',
        ),
    "it-it": (
            'dd/MM/yyyy', 'dddd d MMMM yyyy', 'dddd d MMMM yyyy HH:mm', 'dddd d MMMM yyyy HH:mm:ss',
            'dd/MM/yyyy HH:mm', 'dd/MM/yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "ja-jp": (
            'yyyy/MM/dd', 'yyyy年MMMMd日', 'yyyy年MMMMd日 H:mm', 'yyyy年MMMMd日 H:mm:ss', 'yyyy/MM/dd H:mm',
            'yyyy/MM/dd H:mm:ss', 'MMMMd日', 'MMMMd日', 'yyyy年MMMM', 'yyyy年MMMM', 'H:mm', 'H:mm:ss',
        ),
    "ko-kr": (
            'yyyy-MM-dd', 'yyyy년 MMMM d일 dddd', 'yyyy년 MMMM d일 dddd tt h:mm', 'yyyy년 MMMM d일 dddd tt h:mm:ss',
            'yyyy-MM-dd tt h:mm', 'yyyy-MM-dd tt h:mm:ss', 'MMMM d일', 'MMMM d일', 'yyyy년 MMMM', 'yyyy년 MMMM',
            'tt h:mm', 'tt h:mm:ss',
        ),
    "nl-nl": (
            'd-M-yyyy', 'dddd d MMMM yyyy', 'dddd d MMMM yyyy HH:mm', 'dddd d MMMM yyyy HH:mm:ss',
            'd-M-yyyy HH:mm', 'd-M-yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "pl-pl": (
            'd.MM.yyyy', 'dddd, d MMMM yyyy', 'dddd, d MMMM yyyy HH:mm', 'dddd, d MMMM yyyy HH:mm:ss',
            'd.MM.yyyy HH:mm', 'd.MM.yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "pt-br": (
            'dd/MM/yyyy', 'dddd, d \\d\\e MMMM \\d\\e yyyy', 'dddd, d \\d\\e MMMM \\d\\e yyyy HH:mm',
            'dddd, d \\d\\e MMMM \\d\\e yyyy HH:mm:ss', 'dd/MM/yyyy HH:mm', 'dd/MM/yyyy HH:mm:ss',
            'd \\d\\e MMMM', 'd \\d\\e MMMM', 'MMMM \\d\\e yyyy', 'MMMM \\d\\e yyyy', 'HH:mm', 'HH:mm:ss',
        ),
    "ru-ru": (
            'dd.MM.yyyy', 'd MMMM yyyy г.', 'd MMMM yyyy г. H:mm', 'd MMMM yyyy г. H:mm:ss', 'dd.MM.yyyy H:mm',
            'dd.MM.yyyy H:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'H:mm', 'H:mm:ss',
        ),
    "sv-se": (
            'yyyy-MM-dd', '\\d\\e\\n d MMMM yyyy', '\\d\\e\\n d MMMM yyyy HH:mm',
            '\\d\\e\\n d MMMM yyyy HH:mm:ss', 'yyyy-MM-dd HH:mm', 'yyyy-MM-dd HH:mm:ss', '\\d\\e\\n d MMMM',
            '\\d\\e\\n d MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm', 'HH:mm:ss',
        ),
    "th-th": (
            'd/M/yyyy', 'd MMMM yyyy', 'd MMMM yyyy H:mm', 'd MMMM yyyy H:mm:ss', 'd/M/yyyy H:mm',
            'd/M/yyyy H:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'H:mm', 'H:mm:ss',
        ),
    "tr-tr": (
            'd.MM.yyyy', 'd MMMM yyyy dddd', 'd MMMM yyyy dddd HH:mm', 'd MMMM yyyy dddd HH:mm:ss',
            'd.MM.yyyy HH:mm', 'd.MM.yyyy HH:mm:ss', 'd MMMM', 'd MMMM', 'MMMM yyyy', 'MMMM yyyy', 'HH:mm',
            'HH:mm:ss',
        ),
    "zh-cn": (
            'yyyy/M/d', 'yyyy年MMMd日', 'yyyy年MMMd日 H:mm', 'yyyy年MMMd日 H:mm:ss', 'yyyy/M/d H:mm',
            'yyyy/M/d H:mm:ss', 'MMMd日', 'MMMd日', 'yyyy年MMM', 'yyyy年MMM', 'H:mm', 'H:mm:ss',
        ),
}
