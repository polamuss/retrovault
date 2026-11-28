import unittest
from build import is_rom_hack, is_mobile_system

class CatalogFilterTests(unittest.TestCase):
    def test_explicit_hacks(self):
        for title in ['Game (USA) [FastROM hack by Author v1.0]','Game [Original game hack]','Game (Japan, hack)','Game [randomizer]','Geometry Dash Advance']:
            self.assertTrue(is_rom_hack(title),title)
    def test_legitimate_titles(self):
        for title in ['.hack//G.U. Last Recode','Hack This Game','Siren - New Translation','Mobile Suit Gundam','Angry Birds Trilogy','Super Wiloo Demake','Game [req. PDX hack version]',"UFO [f Famous O'Hack]"]:
            self.assertFalse(is_rom_hack(title),title)
    def test_mobile_systems(self):
        for platform in ['Mobile - J2ME','Mobile - Palm OS','Mobile - Symbian','Android','iOS']:
            self.assertTrue(is_mobile_system(platform),platform)
        for platform in ['Mobile - Zeebo','Nokia - N-Gage','Nintendo - Game Boy Advance']:
            self.assertFalse(is_mobile_system(platform),platform)
