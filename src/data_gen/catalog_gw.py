"""Master data for the mock Games Workshop distribution network.

Product names reference real Games Workshop ranges; codes, prices, costs and
volumes are illustrative only.
"""

# --- Distribution centres -------------------------------------------------
DCS = [
    # dc_id, name, country, region, currency, demand_share, transit_from_notts_days
    ("DC-MEM", "Memphis Distribution Centre", "US", "North America", "USD", 0.40, 21),
    ("DC-NOT", "Nottingham Distribution Centre", "GB", "UK & Ireland", "GBP", 0.30, 0),
    ("DC-EUR", "Rotterdam EU Hub", "NL", "Continental Europe", "EUR", 0.18, 5),
    ("DC-SYD", "Sydney Distribution Centre", "AU", "Asia Pacific", "AUD", 0.12, 35),
]

# Local price multipliers relative to GBP list price (GW prices are set per region)
PRICE_MULT = {"GBP": 1.0, "USD": 1.32, "EUR": 1.20, "AUD": 2.05}
# Fixed FX to GBP used by gold reporting
FX_TO_GBP = {"GBP": 1.0, "USD": 0.79, "EUR": 0.85, "AUD": 0.52}

# --- Suppliers ------------------------------------------------------------
SUPPLIERS = [
    # supplier_id, name, country, base_lead_time_days, lead_time_sd_days, order_cost_gbp
    ("SUP-GWF", "GW Lenton Factory (Plastics)", "GB", 21, 5, 120.0),
    ("SUP-PNT", "Citadel Colour Contract Filler", "GB", 14, 3, 60.0),
    ("SUP-PRT", "Warhammer Print & Publishing", "GB", 18, 6, 80.0),
    ("SUP-TLS", "Hobby Tools Manufacturer", "CN", 35, 9, 90.0),
]

# --- Product families -----------------------------------------------------
# Each family: (category, subcategory, supplier, gbp_price, cost_ratio, case_pack,
#               weight_kg, base_lines_per_day, mean_line_qty)
FAMILY = {
    "combat_patrol": ("Warhammer 40,000", "Combat Patrol", "SUP-GWF", 105.0, 0.28, 4, 1.4, 0.55, 1.6),
    "40k_unit":      ("Warhammer 40,000", "Units", "SUP-GWF", 45.0, 0.25, 6, 0.5, 0.80, 1.8),
    "codex":         ("Warhammer 40,000", "Codex", "SUP-PRT", 35.0, 0.20, 10, 0.9, 0.45, 1.5),
    "spearhead":     ("Age of Sigmar", "Spearhead", "SUP-GWF", 90.0, 0.28, 4, 1.2, 0.35, 1.5),
    "aos_unit":      ("Age of Sigmar", "Units", "SUP-GWF", 42.0, 0.25, 6, 0.5, 0.45, 1.7),
    "battletome":    ("Age of Sigmar", "Battletome", "SUP-PRT", 35.0, 0.20, 10, 0.9, 0.25, 1.4),
    "kill_team":     ("Kill Team", "Kill Team", "SUP-GWF", 60.0, 0.27, 4, 0.8, 0.40, 1.4),
    "horus_heresy":  ("Horus Heresy", "Units", "SUP-GWF", 50.0, 0.26, 4, 0.7, 0.30, 1.5),
    "underworlds":   ("Warhammer Underworlds", "Warband", "SUP-GWF", 35.0, 0.25, 6, 0.4, 0.25, 1.4),
    "starter":       ("Warhammer 40,000", "Starter Set", "SUP-GWF", 70.0, 0.30, 4, 1.8, 0.60, 1.5),
    "paint_base":    ("Citadel Colour", "Base", "SUP-PNT", 4.55, 0.18, 10, 0.03, 1.60, 4.0),
    "paint_layer":   ("Citadel Colour", "Layer", "SUP-PNT", 4.55, 0.18, 10, 0.03, 1.30, 3.5),
    "paint_shade":   ("Citadel Colour", "Shade", "SUP-PNT", 5.50, 0.18, 10, 0.04, 1.40, 3.8),
    "paint_contrast": ("Citadel Colour", "Contrast", "SUP-PNT", 6.30, 0.18, 10, 0.04, 1.50, 3.6),
    "paint_technical": ("Citadel Colour", "Technical", "SUP-PNT", 5.50, 0.18, 10, 0.04, 0.70, 3.0),
    "spray":         ("Citadel Colour", "Spray", "SUP-PNT", 15.50, 0.22, 6, 0.45, 0.80, 2.2),
    "tool":          ("Hobby Tools", "Tools", "SUP-TLS", 16.00, 0.20, 6, 0.15, 0.60, 2.0),
    "brush":         ("Hobby Tools", "Brushes", "SUP-TLS", 6.00, 0.15, 12, 0.02, 0.90, 2.8),
    "novel":         ("Black Library", "Novel", "SUP-PRT", 10.99, 0.22, 20, 0.35, 0.35, 1.6),
    "white_dwarf":   ("Black Library", "Magazine", "SUP-PRT", 9.00, 0.25, 25, 0.25, 0.70, 2.5),
}

FORTY_K_FACTIONS = {
    "Space Marines": ["Intercessors", "Terminator Squad", "Redemptor Dreadnought", "Gladiator Lancer", "Captain in Gravis Armour"],
    "Necrons": ["Necron Warriors", "Skorpekh Destroyers", "Canoptek Wraiths"],
    "Orks": ["Boyz", "Beast Snagga Boyz", "Gretchin"],
    "Tyranids": ["Termagants", "Hormagaunts", "Carnifex"],
    "Astra Militarum": ["Cadian Shock Troops", "Leman Russ Battle Tank"],
    "Aeldari": ["Guardian Defenders", "Wraithguard"],
    "T'au Empire": ["Strike Team", "Crisis Battlesuits"],
    "Chaos Space Marines": ["Legionaries", "Chosen"],
    "Death Guard": ["Plague Marines", "Poxwalkers"],
    "Adepta Sororitas": ["Battle Sisters Squad", "Seraphim"],
    "Adeptus Custodes": ["Custodian Guard"],
    "Grey Knights": ["Strike Squad"],
    "Drukhari": ["Kabalite Warriors"],
    "Genestealer Cults": ["Neophyte Hybrids"],
    "Leagues of Votann": ["Hearthkyn Warriors"],
    "World Eaters": ["Khorne Berzerkers"],
    "Thousand Sons": ["Rubric Marines"],
    "Imperial Knights": ["Knight Paladin"],
    "Adeptus Mechanicus": ["Skitarii"],
    "Blood Angels": ["Sanguinary Guard"],
}

AOS_FACTIONS = {
    "Stormcast Eternals": ["Vindictors", "Liberators", "Prosecutors"],
    "Skaven": ["Clanrats", "Stormvermin", "Rat Ogors"],
    "Sylvaneth": ["Dryads"],
    "Orruk Warclans": ["Kruleboyz Gutrippaz", "Ardboys"],
    "Soulblight Gravelords": ["Deathrattle Skeletons"],
    "Nighthaunt": ["Chainrasps"],
    "Lumineth Realm-lords": ["Vanari Auralan Wardens"],
    "Seraphon": ["Saurus Warriors"],
    "Slaves to Darkness": ["Chaos Warriors"],
    "Flesh-eater Courts": ["Crypt Ghouls"],
    "Ossiarch Bonereapers": ["Mortek Guard"],
    "Kharadron Overlords": ["Arkanaut Company"],
}

KILL_TEAMS = ["Kill Team: Starter Set", "Kill Team: Hivestorm", "Kill Team: Brutal & Cunning", "Kill Team: Exaction Squad",
              "Kill Team: Vespid Stingwings", "Kill Team: Angels of Death", "Kill Team: Plague Marines", "Kill Team: Hand of the Archon"]

HORUS_HERESY = ["Legiones Astartes MKVI Tactical Squad", "Legion Cataphractii Terminators", "Contemptor Dreadnought",
                "Legion Sicaran Battle Tank", "Solar Auxilia Lasrifle Section", "Horus Heresy Age of Darkness Rulebook"]

UNDERWORLDS = ["Underworlds: Embergard", "Underworlds: Zondara's Gravebreakers", "Underworlds: Brethren of the Bolt",
               "Underworlds: Grinkrak's Looncourt"]

STARTERS = ["Warhammer 40,000 Introductory Set", "Warhammer 40,000 Starter Set", "Warhammer 40,000 Ultimate Starter Set",
            "Age of Sigmar Introductory Set", "Age of Sigmar Starter Set", "Age of Sigmar Ultimate Starter Set"]

PAINTS = {
    "paint_base": ["Abaddon Black", "Mephiston Red", "Macragge Blue", "Leadbelcher", "Retributor Armour", "Zandri Dust",
                   "Caliban Green", "Averland Sunset", "Corax White", "Rhinox Hide", "Balthasar Gold", "Death Guard Green",
                   "Kantor Blue", "Mournfang Brown", "Wraithbone", "Grey Seer"],
    "paint_layer": ["Evil Sunz Scarlet", "Calgar Blue", "Ushabti Bone", "Stormhost Silver", "Wild Rider Red", "Moot Green",
                    "Administratum Grey", "Screaming Skull", "Lothern Blue", "Skrag Brown", "Ulthuan Grey", "Auric Armour Gold"],
    "paint_shade": ["Nuln Oil", "Agrax Earthshade", "Reikland Fleshshade", "Druchii Violet", "Seraphim Sepia",
                    "Athonian Camoshade", "Drakenhof Nightshade", "Biel-Tan Green", "Nuln Oil Gloss", "Casandora Yellow"],
    "paint_contrast": ["Black Templar", "Blood Angels Red", "Ultramarines Blue", "Skeleton Horde", "Gryph-hound Orange",
                       "Iyanden Yellow", "Space Wolves Grey", "Aethermatic Blue", "Snakebite Leather", "Warp Lightning",
                       "Leviadon Blue", "Basilicanum Grey", "Guilliman Flesh", "Darkoath Flesh"],
    "paint_technical": ["Typhus Corrosion", "Nihilakh Oxide", "Agrellan Earth", "Lahmian Medium", "Blood for the Blood God",
                        "Mordant Earth", "Stormshield", "Valhallan Blizzard"],
    "spray": ["Chaos Black Spray", "Wraithbone Spray", "Grey Seer Spray", "Leadbelcher Spray", "Munitorum Varnish"],
}

TOOLS = ["Citadel Fine Detail Cutters", "Citadel Mouldline Remover", "Citadel Plastic Glue", "Citadel Hobby Knife",
         "Citadel Colour Painting Handle", "Citadel Colour Palette", "Citadel Water Pot", "Citadel Drybrush Set"]

BRUSHES = ["Citadel S Layer Brush", "Citadel M Layer Brush", "Citadel M Base Brush", "Citadel L Shade Brush",
           "Citadel XS Artificer Layer Brush", "Citadel M Contrast Brush", "Citadel S Dry Brush", "Citadel M Glaze Brush"]

NOVELS = ["Horus Rising", "Eisenhorn: Xenos", "Gaunt's Ghosts: First and Only", "Dark Imperium", "Ciaphas Cain: For the Emperor",
          "The Infinite and the Divine", "Night Lords: The Omnibus", "Ravenor", "Helsreach", "Dominion Genesis"]

# Families where some SKUs launch inside the data window (new releases)
LAUNCH_FAMILIES = {"combat_patrol", "40k_unit", "codex", "spearhead", "aos_unit", "battletome", "kill_team",
                   "horus_heresy", "underworlds", "paint_contrast", "novel"}

# Edition launch event (fictional): a limited launch box that drives a halo across 40K
EDITION_LAUNCH = {
    "name": "Warhammer 40,000 Edition Launch Box (Limited)",
    "preorder_date": "2025-08-30",
    "launch_date": "2025-09-06",
}

# Customer mix: (customer_type, count, order_share, mean_line_qty_multiplier)
CUSTOMER_TYPES = [
    ("Warhammer Store", 560, 0.35, 1.3),
    ("Independent Stockist", 936, 0.40, 1.0),
    ("Webstore", 4, 0.25, 0.6),  # one per DC
]

COUNTRIES_BY_DC = {
    "DC-MEM": [("US", 0.88), ("CA", 0.10), ("MX", 0.02)],
    "DC-NOT": [("GB", 0.90), ("IE", 0.10)],
    "DC-EUR": [("DE", 0.28), ("FR", 0.20), ("NL", 0.10), ("ES", 0.12), ("IT", 0.12), ("SE", 0.08), ("PL", 0.10)],
    "DC-SYD": [("AU", 0.80), ("NZ", 0.12), ("JP", 0.08)],
}
