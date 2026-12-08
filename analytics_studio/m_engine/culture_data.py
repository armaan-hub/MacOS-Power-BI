"""Measured culture data for Date, DateTime, DateTimeZone and Time .ToText (FIX3c1 port).

Generated once from the Power BI answer probes (month, day and AM/PM names, era, date separator, genitive
month forms and the standard letter patterns of each culture). Keys are lower-case culture names.
Months and days are in calendar order; days are Sunday first, as .NET DayOfWeek.
"""

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class CultureData:
    name: str
    calendar: str  # "gregorian", "hijri" (ar-SA) or "buddhist" (th-TH)
    months: Optional[Tuple[str, ...]]  # Gregorian names (None for ar-SA: its names are Hijri)
    hijri_months: Optional[Tuple[str, ...]]  # ar-SA only: Hijri month 1..12 names
    abbr_months: Optional[Tuple[str, ...]]
    days: Tuple[str, ...]
    abbr_days: Tuple[str, ...]
    genitive_months: Optional[Tuple[str, ...]]
    genitive_abbr_months: Optional[Tuple[str, ...]]
    am: str
    pm: str
    era: str
    date_sep: str


LETTERS = "dDfFgGmMyYtT"

# Names in the same order as the calendar (Hijri months for ar-SA).
CULTURES = {
    "ar-sa": CultureData(
        name="ar-SA",
        calendar="hijri",
        months=None,
        hijri_months=(
            'محرم', 'صفر', 'ربيع\xa0الأول', 'ربيع\xa0الثاني', 'جمادى\xa0الأولى', 'جمادى\xa0الثانية', 'رجب',
            'شعبان', 'رمضان', 'شوال', 'ذو\xa0القعدة', 'ذو\xa0الحجة',
        ),
        abbr_months=None,
        days=(
            'الأحد', 'الإثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت',
        ),
        abbr_days=(
            'الأحد', 'الإثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت',
        ),
        genitive_months=None,
        genitive_abbr_months=None,
        am='ص',
        pm='م',
        era='بعد الهجرة',
        date_sep='/',
    ),
    "de-de": CultureData(
        name="de-DE",
        calendar="gregorian",
        months=(
            'Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober',
            'November', 'Dezember',
        ),
        hijri_months=None,
        abbr_months=(
            'Jan', 'Feb', 'Mrz', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez',
        ),
        days=(
            'Sonntag', 'Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag',
        ),
        abbr_days=(
            'So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa',
        ),
        genitive_months=(
            'Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober',
            'November', 'Dezember',
        ),
        genitive_abbr_months=(
            'Jan', 'Feb', 'Mrz', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez',
        ),
        am='',
        pm='',
        era='n. Chr.',
        date_sep='.',
    ),
    "en-gb": CultureData(
        name="en-GB",
        calendar="gregorian",
        months=(
            'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
            'November', 'December',
        ),
        hijri_months=None,
        abbr_months=(
            'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
        ),
        days=(
            'Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
        ),
        abbr_days=(
            'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat',
        ),
        genitive_months=(
            'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
            'November', 'December',
        ),
        genitive_abbr_months=(
            'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
        ),
        am='AM',
        pm='PM',
        era='A.D.',
        date_sep='/',
    ),
    "en-us": CultureData(
        name="en-US",
        calendar="gregorian",
        months=(
            'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
            'November', 'December',
        ),
        hijri_months=None,
        abbr_months=(
            'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
        ),
        days=(
            'Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
        ),
        abbr_days=(
            'Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat',
        ),
        genitive_months=(
            'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
            'November', 'December',
        ),
        genitive_abbr_months=(
            'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
        ),
        am='AM',
        pm='PM',
        era='A.D.',
        date_sep='/',
    ),
    "es-es": CultureData(
        name="es-ES",
        calendar="gregorian",
        months=(
            'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
            'noviembre', 'diciembre',
        ),
        hijri_months=None,
        abbr_months=(
            'ene.', 'feb.', 'mar.', 'abr.', 'may.', 'jun.', 'jul.', 'ago.', 'sep.', 'oct.', 'nov.', 'dic.',
        ),
        days=(
            'domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado',
        ),
        abbr_days=(
            'do.', 'lu.', 'ma.', 'mi.', 'ju.', 'vi.', 'sá.',
        ),
        genitive_months=(
            'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
            'noviembre', 'diciembre',
        ),
        genitive_abbr_months=(
            'ene.', 'feb.', 'mar.', 'abr.', 'may.', 'jun.', 'jul.', 'ago.', 'sep.', 'oct.', 'nov.', 'dic.',
        ),
        am='',
        pm='',
        era='d. C.',
        date_sep='/',
    ),
    "fr-fr": CultureData(
        name="fr-FR",
        calendar="gregorian",
        months=(
            'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
            'novembre', 'décembre',
        ),
        hijri_months=None,
        abbr_months=(
            'janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.',
        ),
        days=(
            'dimanche', 'lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi',
        ),
        abbr_days=(
            'dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.',
        ),
        genitive_months=(
            'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
            'novembre', 'décembre',
        ),
        genitive_abbr_months=(
            'janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.',
        ),
        am='',
        pm='',
        era='ap. J.-C.',
        date_sep='/',
    ),
    "hi-in": CultureData(
        name="hi-IN",
        calendar="gregorian",
        months=(
            'जनवरी', 'फरवरी', 'मार्च', 'अप्रैल', 'मई', 'जून', 'जुलाई', 'अगस्त', 'सितम्बर', 'अक्तूबर', 'नवम्बर',
            'दिसम्बर',
        ),
        hijri_months=None,
        abbr_months=(
            'जनवरी', 'फरवरी', 'मार्च', 'अप्रैल', 'मई', 'जून', 'जुलाई', 'अगस्त', 'सितम्बर', 'अक्तूबर', 'नवम्बर',
            'दिसम्बर',
        ),
        days=(
            'रविवार', 'सोमवार', 'मंगलवार', 'बुधवार', 'गुरुवार', 'शुक्रवार', 'शनिवार',
        ),
        abbr_days=(
            'रवि.', 'सोम.', 'मंगल.', 'बुध.', 'गुरु.', 'शुक्र.', 'शनि.',
        ),
        genitive_months=(
            'जनवरी', 'फरवरी', 'मार्च', 'अप्रैल', 'मई', 'जून', 'जुलाई', 'अगस्त', 'सितम्बर', 'अक्तूबर', 'नवम्बर',
            'दिसम्बर',
        ),
        genitive_abbr_months=(
            'जनवरी', 'फरवरी', 'मार्च', 'अप्रैल', 'मई', 'जून', 'जुलाई', 'अगस्त', 'सितम्बर', 'अक्तूबर', 'नवम्बर',
            'दिसम्बर',
        ),
        am='पूर्वाह्न',
        pm='अपराह्न',
        era='A.D.',
        date_sep='-',
    ),
    "it-it": CultureData(
        name="it-IT",
        calendar="gregorian",
        months=(
            'gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre',
            'ottobre', 'novembre', 'dicembre',
        ),
        hijri_months=None,
        abbr_months=(
            'gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic',
        ),
        days=(
            'domenica', 'lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato',
        ),
        abbr_days=(
            'dom', 'lun', 'mar', 'mer', 'gio', 'ven', 'sab',
        ),
        genitive_months=(
            'gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre',
            'ottobre', 'novembre', 'dicembre',
        ),
        genitive_abbr_months=(
            'gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic',
        ),
        am='',
        pm='',
        era='d.C.',
        date_sep='/',
    ),
    "ja-jp": CultureData(
        name="ja-JP",
        calendar="gregorian",
        months=(
            '1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月',
        ),
        hijri_months=None,
        abbr_months=(
            '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12',
        ),
        days=(
            '日曜日', '月曜日', '火曜日', '水曜日', '木曜日', '金曜日', '土曜日',
        ),
        abbr_days=(
            '日', '月', '火', '水', '木', '金', '土',
        ),
        genitive_months=(
            '1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月',
        ),
        genitive_abbr_months=(
            '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12',
        ),
        am='午前',
        pm='午後',
        era='西暦',
        date_sep='/',
    ),
    "ko-kr": CultureData(
        name="ko-KR",
        calendar="gregorian",
        months=(
            '1월', '2월', '3월', '4월', '5월', '6월', '7월', '8월', '9월', '10월', '11월', '12월',
        ),
        hijri_months=None,
        abbr_months=(
            '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12',
        ),
        days=(
            '일요일', '월요일', '화요일', '수요일', '목요일', '금요일', '토요일',
        ),
        abbr_days=(
            '일', '월', '화', '수', '목', '금', '토',
        ),
        genitive_months=(
            '1월', '2월', '3월', '4월', '5월', '6월', '7월', '8월', '9월', '10월', '11월', '12월',
        ),
        genitive_abbr_months=(
            '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12',
        ),
        am='오전',
        pm='오후',
        era='서기',
        date_sep='-',
    ),
    "nl-nl": CultureData(
        name="nl-NL",
        calendar="gregorian",
        months=(
            'januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober',
            'november', 'december',
        ),
        hijri_months=None,
        abbr_months=(
            'jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec',
        ),
        days=(
            'zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag',
        ),
        abbr_days=(
            'zo', 'ma', 'di', 'wo', 'do', 'vr', 'za',
        ),
        genitive_months=(
            'januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober',
            'november', 'december',
        ),
        genitive_abbr_months=(
            'jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec',
        ),
        am='',
        pm='',
        era='n.Chr.',
        date_sep='-',
    ),
    "pl-pl": CultureData(
        name="pl-PL",
        calendar="gregorian",
        months=(
            'styczeń', 'luty', 'marzec', 'kwiecień', 'maj', 'czerwiec', 'lipiec', 'sierpień', 'wrzesień',
            'październik', 'listopad', 'grudzień',
        ),
        hijri_months=None,
        abbr_months=(
            'sty', 'lut', 'mar', 'kwi', 'maj', 'cze', 'lip', 'sie', 'wrz', 'paź', 'lis', 'gru',
        ),
        days=(
            'niedziela', 'poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota',
        ),
        abbr_days=(
            'niedz.', 'pon.', 'wt.', 'śr.', 'czw.', 'pt.', 'sob.',
        ),
        genitive_months=(
            'stycznia', 'lutego', 'marca', 'kwietnia', 'maja', 'czerwca', 'lipca', 'sierpnia', 'września',
            'października', 'listopada', 'grudnia',
        ),
        genitive_abbr_months=(
            'sty', 'lut', 'mar', 'kwi', 'maj', 'cze', 'lip', 'sie', 'wrz', 'paź', 'lis', 'gru',
        ),
        am='AM',
        pm='PM',
        era='n.e.',
        date_sep='.',
    ),
    "pt-br": CultureData(
        name="pt-BR",
        calendar="gregorian",
        months=(
            'janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro',
            'outubro', 'novembro', 'dezembro',
        ),
        hijri_months=None,
        abbr_months=(
            'jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez',
        ),
        days=(
            'domingo', 'segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira', 'sábado',
        ),
        abbr_days=(
            'dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb',
        ),
        genitive_months=(
            'janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro',
            'outubro', 'novembro', 'dezembro',
        ),
        genitive_abbr_months=(
            'jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez',
        ),
        am='',
        pm='',
        era='d.C.',
        date_sep='/',
    ),
    "ru-ru": CultureData(
        name="ru-RU",
        calendar="gregorian",
        months=(
            'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь',
            'Ноябрь', 'Декабрь',
        ),
        hijri_months=None,
        abbr_months=(
            'янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек',
        ),
        days=(
            'воскресенье', 'понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота',
        ),
        abbr_days=(
            'Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб',
        ),
        genitive_months=(
            'января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября',
            'ноября', 'декабря',
        ),
        genitive_abbr_months=(
            'янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек',
        ),
        am='',
        pm='',
        era='наша эра',
        date_sep='.',
    ),
    "sv-se": CultureData(
        name="sv-SE",
        calendar="gregorian",
        months=(
            'januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti', 'september', 'oktober',
            'november', 'december',
        ),
        hijri_months=None,
        abbr_months=(
            'jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec',
        ),
        days=(
            'söndag', 'måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag',
        ),
        abbr_days=(
            'sön', 'mån', 'tis', 'ons', 'tor', 'fre', 'lör',
        ),
        genitive_months=(
            'januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti', 'september', 'oktober',
            'november', 'december',
        ),
        genitive_abbr_months=(
            'jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec',
        ),
        am='',
        pm='',
        era='A.D.',
        date_sep='-',
    ),
    "th-th": CultureData(
        name="th-TH",
        calendar="buddhist",
        months=(
            'มกราคม', 'กุมภาพันธ์', 'มีนาคม', 'เมษายน', 'พฤษภาคม', 'มิถุนายน', 'กรกฎาคม', 'สิงหาคม', 'กันยายน',
            'ตุลาคม', 'พฤศจิกายน', 'ธันวาคม',
        ),
        hijri_months=None,
        abbr_months=(
            'ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.',
        ),
        days=(
            'อาทิตย์', 'จันทร์', 'อังคาร', 'พุธ', 'พฤหัสบดี', 'ศุกร์', 'เสาร์',
        ),
        abbr_days=(
            'อา.', 'จ.', 'อ.', 'พ.', 'พฤ.', 'ศ.', 'ส.',
        ),
        genitive_months=(
            'มกราคม', 'กุมภาพันธ์', 'มีนาคม', 'เมษายน', 'พฤษภาคม', 'มิถุนายน', 'กรกฎาคม', 'สิงหาคม', 'กันยายน',
            'ตุลาคม', 'พฤศจิกายน', 'ธันวาคม',
        ),
        genitive_abbr_months=(
            'ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.',
        ),
        am='AM',
        pm='PM',
        era='พ.ศ.',
        date_sep='/',
    ),
    "tr-tr": CultureData(
        name="tr-TR",
        calendar="gregorian",
        months=(
            'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim',
            'Kasım', 'Aralık',
        ),
        hijri_months=None,
        abbr_months=(
            'Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara',
        ),
        days=(
            'Pazar', 'Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi',
        ),
        abbr_days=(
            'Paz', 'Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt',
        ),
        genitive_months=(
            'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim',
            'Kasım', 'Aralık',
        ),
        genitive_abbr_months=(
            'Oca', 'Şub', 'Mar', 'Nis', 'May', 'Haz', 'Tem', 'Ağu', 'Eyl', 'Eki', 'Kas', 'Ara',
        ),
        am='ÖÖ',
        pm='ÖS',
        era='MS',
        date_sep='.',
    ),
    "zh-cn": CultureData(
        name="zh-CN",
        calendar="gregorian",
        months=(
            '一月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '十一月', '十二月',
        ),
        hijri_months=None,
        abbr_months=(
            '1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月',
        ),
        days=(
            '星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六',
        ),
        abbr_days=(
            '周日', '周一', '周二', '周三', '周四', '周五', '周六',
        ),
        genitive_months=(
            '一月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '十一月', '十二月',
        ),
        genitive_abbr_months=(
            '1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月',
        ),
        am='上午',
        pm='下午',
        era='公元',
        date_sep='/',
    ),
}
