"""Compose the integral stator duct in the unchanged assembly frame."""

from datum import datum
from exterior import apply as apply_exterior
from flangeBores import apply as apply_flangeBores
from motorBores import apply as apply_motorBores
from pressureTaps import apply as apply_pressureTaps

result = apply_pressureTaps(apply_motorBores(apply_flangeBores(apply_exterior(datum))))
