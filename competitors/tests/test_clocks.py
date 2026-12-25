import time

from django.test import SimpleTestCase

from competitors.clocks import is_clock, still
from competitors.text import is_noise_line

ONLY_TIME = [
    "4h", "13min", "13 mins", "4 hrs ago", "an hour ago", "just now", "Updated 5 hours ago", "24 December 2026",
    "Thursday 24 December 2026, 14:30", "24/12/2026", "2026-12-24 14:30", "2 days ago", "3d",
    "vor 49 Min", "vor 49 Min.", "vor einer Stunde", "Donnerstag, 24. Dezember 2026", "Do. 24. Dez. 2026",
    "Aktualisiert: 24.12.2026, 14:30 Uhr", "Heute, 14:30 Uhr", "Stand: 24.12.2026", "vor 3 Tagen",
    "24 décembre 2026", "jeudi 24 décembre 2026 à 14h30", "il y a 3 heures", "Publié le 24 décembre 2026", "il y a 2 j",
    "Mis à jour le 24 déc. 2026", "Mis à jour il y a 5 min",
    "24 de diciembre de 2026", "jueves, 24 de diciembre de 2026", "hace 5 horas", "Actualizado hace 2 días",
    "Hoy, 14:30", "24 dic 2026",
    "24 dicembre 2026", "giovedì 24 dicembre 2026", "5 ore fa", "un'ora fa", "Aggiornato il 24 dicembre 2026 alle 14:30",
    "24 de dezembro de 2026", "quinta-feira, 24 de dezembro de 2026", "há 5 horas", "5 horas atrás",
    "Atualizado em 24/12/2026 às 14h30",
    "24 december 2026", "donderdag 24 december 2026", "5 uur geleden", "Bijgewerkt op 24 dec 2026",
    "24 grudnia 2026", "czwartek, 24 grudnia 2026", "5 godzin temu", "godzinę temu", "Aktualizacja: 24.12.2026 14:30",
    "4時間前", "13分前", "2026年12月24日", "12月24日(木) 14時30分", "更新: 2026年12月24日 14:30", "２日前", "2026年12月24日 木曜日",
    "४ घण्टा अघि", "2 दिन अघि", "२०८३ पुस ९ गते", "बिहीबार, पुस ९, २०८३", "प्रकाशित: २०८३ पुस ९", "24 डिसेम्बर 2026",
]
REAL = [
    "", "World", "Set 5", "£49", "250,000", "12 Monate", "30 jours", "Mindestlaufzeit 24 Monate", "Offer ends 24 December 2026",
    "Montag 9:00 bis 18:00", "Montag", "Mai", "4 bedrooms", "13 minute read", "5 Jahre Garantie", "Lieferung in 24h",
    "Top 10", "Chapter 4", "vor Ort", "10月号", "日本", "24時間営業", "घण्टा", "पुस मेला २०८३", "5%", "Mar 5", "do 5 sets",
]


class ClockTests(SimpleTestCase):
    def test_only_a_time(self):
        for line in ONLY_TIME:
            with self.subTest(line=line):
                self.assertTrue(is_clock(line))
                self.assertTrue(is_noise_line(line))

    def test_real_text(self):
        for line in REAL:
            with self.subTest(line=line):
                self.assertFalse(is_clock(line))

    def test_time_inside_a_line(self):
        for a, b in (
            ("4 hrs ago World", "5 hrs ago World"), ("Anna, vor 49 Min.", "Anna, vor 2 Std."), ("Anna il y a 3 h", "Anna il y a 1 jour"),
            ("Título hace una hora", "Título hace 2 horas"), ("Titolo 5 ore fa", "Titolo un'ora fa"),
            ("há 5 minutos Economia", "há 1 hora Economia"), ("Sport 5 minuten geleden", "Sport 1 uur geleden"),
            ("Net binnen • Sport", "7 min. geleden • Sport"), ("Sport 5 minut temu", "Sport godzinę temu"), ("経済 4時間前", "経済 5時間前"), ("समाचार ४ घण्टा अघि", "समाचार ५ घण्टा अघि"),
        ):
            with self.subTest(a=a):
                self.assertEqual(still(a), still(b))
                self.assertNotEqual(still(a), still(b + " new"))
        for a, b in (("Offer ends 24 December 2026", "Offer ends 31 December 2026"), ("5 days left", "4 days left"), ("Just in case", "In case"),
                     ("4 hrs ago World", "4 hrs ago Business")):
            self.assertNotEqual(still(a), still(b))

    def test_long_lines_are_quick(self):
        at = time.process_time()
        for line in ("1" * 200_000, "1 " * 100_000, "vor " * 50_000, "a" * 200_000, "il y a " * 30_000):
            is_noise_line(line), still(line)
        # a slow pattern takes minutes
        self.assertLess(time.process_time() - at, 20)
