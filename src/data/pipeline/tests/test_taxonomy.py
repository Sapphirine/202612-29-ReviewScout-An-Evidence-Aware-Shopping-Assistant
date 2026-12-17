import unittest
from data_pipeline.taxonomy import classify_electronics
from data_pipeline.transform import product

class TaxonomyTests(unittest.TestCase):
    def test_explicit_wristband_leaf(self):
        self.assertEqual(classify_electronics({'categories':['Electronics','Wearable Technology','Clips, Arm & Wristbands']})[0],'accessories')
        self.assertEqual(classify_electronics({'categories':['Electronics','Wearable Technology','Smartwatches']})[0],'wearables')
    def test_deepest_path_and_accessory(self):
        for path, expected in [(['Electronics','Computers & Accessories','Computers & Tablets','Laptops'],'computers'), (['Electronics','Computers & Accessories','Laptop Accessories','Cases'],'accessories'), (['Electronics','Computer Accessories & Peripherals','Keyboards'],'keyboard'), (['Electronics','Headphones, Earbuds & Accessories','Earbud Headphones'],'earbuds'), (['Electronics','Camera & Photo','Digital Cameras'],'cameras'), (['Electronics','Camera & Photo','Digital Cameras','Accessories'],'accessories'), ([], 'other_electronics'), (['Electronics','Novel Device'],'other_electronics')]:
            self.assertEqual(classify_electronics({'categories':path})[0],expected)
    def test_unknown_and_accessories_retained(self):
        for cats in [[],['Electronics','Cases']]:
            p,a=product({'parent_asin':'X','title':'Case','categories':cats},scope='electronics')
            self.assertIsNotNone(p)
            self.assertEqual(a['source_categories'],cats)
            self.assertEqual(p['attributes'],{})

if __name__=='__main__':unittest.main()
