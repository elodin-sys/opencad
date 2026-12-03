import cadquery as cq

plateSizeX = 150.0
plateSizeY = 150.0
plateThickness = 5.0
holeDiameter = 10.0

assert min(plateSizeX, plateSizeY, plateThickness) > 0, "Stock dimensions must be positive"
assert 0 < holeDiameter < min(plateSizeX, plateSizeY), "Bore must fit inside the plate"

plate = cq.Workplane("XY").rect(plateSizeX, plateSizeY).extrude(-plateThickness)
result = plate.faces(">Z").workplane().hole(holeDiameter, clean=True)
