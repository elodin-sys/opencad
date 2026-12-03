from build123d import Align, Compound, Plane, Polygon, Rectangle, extrude

cubeSize = 20.0
glyphHeight = 13.0
recessDepth = 0.9
strokeWidth = 2.25

minimumLand = 3.0
assert glyphHeight > 0 and cubeSize - glyphHeight >= 2 * minimumLand, "insufficient cap-height land"
assert 0 < recessDepth < minimumLand, "pockets must be blind and mutually disjoint"
assert 0 < strokeWidth < glyphHeight, "strokeWidth must fit the capital"


def glyph_tool(regular, bold, master_strokes, frame):
    """Interpolate matching DejaVu Sans 2.35 master vertices in font units."""
    scale = glyphHeight / 1493
    thin, thick = master_strokes
    blend = (strokeWidth / scale - thin) / (thick - thin)
    assert 0 <= blend <= 1, "requested stroke lies outside the Regular to Bold range"
    points = [
        (scale * (left + blend * (right - left)), scale * (low + blend * (high - low)))
        for (left, low), (right, high) in zip(regular, bold, strict=True)
    ]
    ink = Polygon(*points, align=(Align.CENTER, Align.CENTER))
    assert cubeSize - ink.bounding_box().size.X >= 2 * minimumLand, "insufficient side land"
    return frame * extrude(ink, recessDepth + 0.02, dir=(0, 0, 1))


datum = extrude(Rectangle(cubeSize, cubeSize, align=(Align.MIN, Align.MIN)), cubeSize)
middle = cubeSize / 2
floor = cubeSize - recessDepth
front = Plane(origin=(floor, middle, middle), x_dir=(0, 1, 0), z_dir=(1, 0, 0))
frontX = glyph_tool(
    (
        (129, 1493),
        (346, 1493),
        (717, 938),
        (1090, 1493),
        (1307, 1493),
        (827, 776),
        (1339, 0),
        (1122, 0),
        (702, 635),
        (279, 0),
        (61, 0),
        (594, 797),
    ),
    (
        (59, 1493),
        (461, 1493),
        (788, 1012),
        (1114, 1493),
        (1518, 1493),
        (1020, 762),
        (1538, 0),
        (1137, 0),
        (788, 510),
        (442, 0),
        (39, 0),
        (557, 762),
    ),
    (181, 333),
    front,
)
right = Plane(origin=(middle, floor, middle), x_dir=(-1, 0, 0), z_dir=(0, 1, 0))
rightY = glyph_tool(
    ((-4, 1493), (213, 1493), (627, 879), (1038, 1493), (1255, 1493), (727, 711), (727, 0), (524, 0), (524, 711)),
    ((-20, 1493), (401, 1493), (741, 961), (1081, 1493), (1503, 1493), (934, 629), (934, 0), (549, 0), (549, 629)),
    (191, 367),
    right,
)
top = Plane(origin=(middle, middle, floor), x_dir=(0, 1, 0), z_dir=(0, 0, 1))
topZ = glyph_tool(
    (
        (115, 1493),
        (1288, 1493),
        (1288, 1339),
        (344, 170),
        (1311, 170),
        (1311, 0),
        (92, 0),
        (92, 154),
        (1036, 1323),
        (115, 1323),
    ),
    (
        (115, 1493),
        (1370, 1493),
        (1370, 1260),
        (569, 291),
        (1393, 291),
        (1393, 0),
        (92, 0),
        (92, 233),
        (893, 1202),
        (115, 1202),
    ),
    (178, 311),
    top,
)
result = datum - Compound([frontX, rightY, topZ])
