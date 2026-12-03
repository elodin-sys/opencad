# Order-028 frozen sections (fixtures of the `OH` template tests)

Byte-for-byte copies from the order-028 design spike; they contain no truth outputs. The
order-029 parity arrays of four sections were retired by order 030 once the golden-hash tests
(`tests/fixtures/devset-golden.json`) pinned the template; they remain in
`results/_spikes/opengrid/028-oh-design-spike/reference/`.

`s35r-tip-notch/` freezes the Stage 35 rotor tip section used for the re-entrant wedge test:
`loop.npy` is `028-oh-design-spike/sections/s35r-tip.loop.npy` (the stored section at span 1.0 of
`cases/stage-35/rotor.json`, SHA-256 `be2c6458…7d`), and `section.json` its LE index, pitch,
stations and chord from `028-oh-design-spike/sections/sections.json`.

`syn-camber/` is the cambered vane frozen by the spike before any mesh: `definition.json` is
`028-oh-design-spike/sections/syn-camber.json` (definition SHA-256 `f49acda7…57546`), and
`loop.npy` its dense 16,385-point sampling `028-oh-design-spike/sections/syn-camber.loop.npy`,
against which the sealed authority `cases/synthetic-cascade/camber-case.json` is checked.

SHA-256 of the copies:

```
a7e58b712d70a342adddf4cee8c14f3dd3b587cb274d54f238cb0f8b5469ef13  s35r-tip-notch/loop.npy
c09b453dd2fd66a90ab6b5c5a0343f9cf821a976d27c439d8fc92562e557060e  s35r-tip-notch/section.json
f43ec85dc3595ee8838ffa3b5881aca8dc460d84a41613df30deae2e3dd02b83  syn-camber/definition.json
a4f44c2a19fb03d8f695caa8ce41efd59ef2fbbec20128d6a84adf1f9a2fe1ad  syn-camber/loop.npy
```
