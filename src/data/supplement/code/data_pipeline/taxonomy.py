"""Versioned Electronics category mapping; deepest exact source label wins."""
VERSION = 'electronics-v2'
LABELS = {
 'earbuds': ['Earbud Headphones'],
 'keyboard': ['Keyboards', 'Computer Keyboards', 'Keyboard & Mouse Combos'],
 'headphones': ['Over-Ear Headphones', 'On-Ear Headphones', 'Open-Ear Headphones'],
 'speakers': ['Speakers', 'Portable Bluetooth Speakers', 'Computer Speakers', 'Sound Bars'],
 'computers': ['Computers & Tablets'],
 'monitors': ['Monitors'],
 'mobile_phones': ['Cell Phones', 'Smartphones'],
 'cameras': ['Digital Cameras', 'Video Cameras', 'Camcorders', 'Surveillance Cameras', 'Webcams'],
 'networking': ['Networking Products'],
 'storage': ['Data Storage'],
 'accessories': ['Accessories', 'Cases', 'Bags & Cases', 'Bags, Cases & Sleeves', 'Covers', 'Earpads', 'Adapters', 'Power Accessories', 'Laptop Accessories', 'Tablet Accessories', 'Headphone Accessories', 'Earbud Headphone Accessories', 'Arm & Wristband Accessories', 'Cables & Accessories', 'Keyboard & Mice Accessories', 'Camera & Photo Accessories', 'Home Audio Accessories', 'MP3 & MP4 Player Accessories'],
 'computer_components': ['Computer Components', 'Laptop Replacement Parts'],
 'computer_peripherals': ['Computer Accessories & Peripherals'],
 'television_video': ['Television & Video'],
 'audio': ['Home Audio', 'Portable Audio & Video'],
 'wearables': ['Wearable Technology'],
 'camera_photo': ['Camera & Photo'],
 'gps': ['GPS & Navigation'],
 'car_electronics': ['Car & Vehicle Electronics', 'Car Electronics'],
 'ebook_readers': ['eBook Readers'],
 'other_electronics': [],
}
LABELS['accessories'].append('Clips, Arm & Wristbands')
ALLOWED = tuple(LABELS)

def classify_electronics(raw):
    path = raw.get('categories') or []
    if not isinstance(path, list):
        path = []
    lookup = {label.casefold(): category for category, labels in LABELS.items() for label in labels}
    for label in reversed(path):
        if isinstance(label, str) and label.casefold() in lookup:
            return lookup[label.casefold()], 'source_category:' + label
    return 'other_electronics', 'source_Electronics_file_unmapped_or_missing_path'

def contract():
    return dict(version=VERSION, scope='All categories in the Electronics source file, including accessories; bounded records, not full dataset', allowed_values=list(ALLOWED), source_labels=LABELS, policy='Deepest exact case-insensitive source category label wins; no title guesses; unmatched paths map to other_electronics', attributes_policy='Existing boolean evidence-backed schema; empty means unknown, not false')
