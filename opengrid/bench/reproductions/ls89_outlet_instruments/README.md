# MUR43 downstream pressure instruments

At 53 mm downstream of the vane leading edge, six of the 24 published endwall-rack readings are outside the complete simulated Mach range on each of the three public meshes. Ten are outside when only the graphical radius is used. The instrument-aware comparison allows the whole plotted marker and ±0.5% of each static and upstream total pressure reading. On these meshes one instrument reads lower than the simulated Mach range and five read higher. This compares a finite-rig endwall with a two-dimensional periodic passage. The required blade-loading measurements and the optional MUR235 thermal mesh uncertainty have separate criteria. [Original VKI TN174, pp. 6–8 in the printed report](https://repository.tudelft.nl/file/File_dc4dcd7d-fb8a-4cd2-8ac3-b8f8ced73ccb) · [Public MUR43 Figure 3](https://iris.polito.it/retrieve/handle/11583/2761079/e384c431-53ef-d4b2-e053-9f05fe0a1d67/ETC2019-413.pdf#page=13)

From the repository root, replay the public three-mesh result or select a single already collected candidate role.

```sh
python3 -IB opengrid/bench/reproductions/ls89_outlet_instruments/check.py
python3 -IB opengrid/bench/reproductions/ls89_outlet_instruments/check.py \
  --campaign-release "$REGISTERED_RELEASE_SHA256" --role repair
```

Candidate mode also accepts `--role healthy`. Use the project Python environment for its campaign-record YAML dependency. The ordinary coordinator's prospective release and independent return must name this role of `ls-89/outlet-station`. The reader authenticates the issued settings, observed solver, reducer, native source and reduced pressure station independently for each of the three meshes. The physical meaning of the issued section remains the coordinator's responsibility. Candidate reductions must sample the full 57.5 mm pitch at 53 mm from the leading edge, with absolute static pressure in Pa and 143500 Pa inlet total pressure. The public original authenticates the distributed simulation reduction and plotted measurements by their combined uncompressed SHA-256 `213b1cadb35d01152b88a80f3ccab210e5369e88d8960aef8aec6eff38ebc10a`. [Ordinary campaign evidence schema](../CAMPAIGN-QUALIFICATION.md)

Exit 0 means every individual measurement interval overlaps each simulated range. Exit 1 means at least one interval misses. Exit 2 means the case, files or receipts could not be verified. Tap numbers start at 1 in increasing transverse order. Individual agreement permits separate pressure errors at each tap. It gives no joint probability, actual sampling phase, calibrated apparatus correction or campaign admission. The existing 23-check campaign still uses its historically enrolled graphic comparison.

In the independently reproduced public study, requiring one common upstream Pitot reading leaves at least seven conflicts. Requiring a single phase for the nominal rack as well leaves 13. The source provides neither a calibration covariance matrix nor an as-built transverse survey. Those conditional observations remain outside this optional receiver. The study's method SHA-256 is `db46f4fb8faa8bdb67fdcfc21fd96dbf756d782c04bc12d1f04627e9ad7e6f3e` and the independent result is `3433c10d13bbc78de522c3fd0ddb9e15a158ca17f3ea1165be772ae55a5bf3ae`.
