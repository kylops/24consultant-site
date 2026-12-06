"""Amazon.ca fee tables used by the revenue calculator (CAD).

Source: sell.amazon.ca/pricing (referral fees, FBA fulfilment fees, monthly storage per cubic metre), read December 2026.
Size-tier limits follow Amazon.ca's published product size tiers. Amazon changes these tables from time to time;
the calculator shows the date below and every rate can be overridden in the calculator itself.
"""
CHECKED = '2026-12'

# (key, label, [(up_to_price or None, rate)], minimum CAD)
REFERRAL = [
    ('everything', 'Everything Else / 其他', [(None, .15)], .40),
    ('home', 'Home and Kitchen / 家居厨房', [(None, .15)], .40),
    ('tools', 'Tools and Home Improvement / 工具与家装', [(None, .15)], .40),
    ('garden', 'Lawn and Garden / 草坪园艺', [(None, .15)], .40),
    ('auto', 'Automotive and Powersports / 汽车', [(None, .12)], .40),
    ('electronics', 'Consumer Electronics / 消费电子', [(None, .08)], .40),
    ('elec_acc', 'Electronic Accessories / 电子配件', [(100, .15), (None, .08)], .40),
    ('computers', 'Computers / 电脑', [(None, .08)], .40),
    ('compact_app', 'Compact Appliances / 小家电', [(300, .15), (None, .08)], .40),
    ('fullsize_app', 'Full-Size Appliances / 大家电', [(300, .15), (None, .08)], .40),
    ('furniture', 'Furniture / 家具', [(250, .15), (None, .10)], .40),
    ('office', 'Office Products / 办公用品', [(None, .15)], .40),
    ('pet', 'Pet Products / 宠物用品', [(None, .15)], .40),
    ('sports', 'Sports and Outdoors / 运动户外', [(None, .15)], .40),
    ('toys', 'Toys and Games / 玩具', [(None, .15)], .40),
    ('baby', 'Baby Products / 母婴（≤$15 为 8%）', [('le15', .08), (None, .15)], .40),
    ('beauty', 'Beauty, Health and Personal Care / 美妆个护（≤$15 为 8%）', [('le15', .08), (None, .15)], .40),
    ('grocery', 'Grocery and Gourmet / 食品（≤$20 为 8%）', [('le20', .08), (None, .15)], 0),
    ('industrial', 'Business, Industrial and Scientific / 工业', [(None, .12)], .40),
    ('power_tools', 'Base Equipment Power Tools / 电动工具', [(None, .12)], .40),
    ('clothing', 'Clothing and Accessories / 服装（<$20 为 10%）', [('lt20', .10), (None, .17)], .40),
    ('footwear', 'Footwear / 鞋', [(None, .15)], .40),
    ('luggage', 'Backpacks, Handbags and Luggage / 箱包', [(None, .15)], .40),
    ('jewelry', 'Jewelry / 珠宝', [(325, .20), (None, .05)], .40),
    ('watches', 'Watches / 手表', [(1500, .16), (None, .03)], .40),
    ('mattress', 'Mattresses / 床垫', [(None, .15)], .40),
    ('music', 'Musical Instruments and AV / 乐器音响', [(None, .15)], .40),
    ('device_acc', 'Amazon Device Accessories / 亚马逊设备配件', [(None, .45)], .40),
]

# FBA fulfilment fee per unit by shipping weight (grams, upper bound inclusive)
ENVELOPE = [(100, 4.46), (200, 4.71), (300, 5.01), (400, 5.28), (500, 5.62)]
STANDARD = [(100, 5.92), (200, 6.12), (300, 6.36), (400, 6.73), (500, 7.23), (600, 7.40), (700, 7.71), (800, 7.95), (900, 8.25),
            (1000, 8.49), (1100, 8.58), (1200, 8.84), (1300, 9.04), (1400, 9.29), (1500, 9.60)]
STANDARD_OVER = dict(base=10.32, per100=0.09, from_g=1500, max_g=9000)          # above 1.5 kg: base + per 100 g
OVERSIZE = {   # first 500 g, then per additional 500 g
    'small': dict(first=15.43, per500=0.46), 'medium': dict(first=37.78, per500=0.52),
    'large': dict(first=82.20, per500=0.58), 'special': dict(first=150.78, per500=0.58)}
LOW_PRICE = dict(under=14.0, discount=0.80)        # items priced under $14 pay $0.80 less
PEAK_EXTRA = 0.39                                  # holiday peak (Oct 15 - Jan 14): about CAD 0.39 more per unit on average

# size tiers (cm, kg) - longest, median, shortest, weight; oversize by longest side and length + girth
TIERS = dict(envelope=dict(l=38, m=27, s=2, kg=0.5), standard=dict(l=45, m=35, s=20, kg=9),
             small=dict(l=152, lg=330, kg=32), medium=dict(l=270, lg=330, kg=68), large=dict(l=270, lg=419, kg=68))
DIM_DIVISOR = 5000      # dimensional weight (kg) = L x W x H (cm) / 5000, used for standard and oversize

# monthly storage, CAD per cubic metre
STORAGE = dict(standard=dict(off=40.0, peak=77.0), oversize=dict(off=28.0, peak=49.0))

def as_json():
    return dict(checked=CHECKED, referral=[dict(k=k, label=l, tiers=[[t, r] for t, r in tiers], min=m) for k, l, tiers, m in REFERRAL],
                envelope=ENVELOPE, standard=STANDARD, standard_over=STANDARD_OVER, oversize=OVERSIZE, low_price=LOW_PRICE, peak_extra=PEAK_EXTRA,
                tiers=TIERS, dim_divisor=DIM_DIVISOR, storage=STORAGE)
