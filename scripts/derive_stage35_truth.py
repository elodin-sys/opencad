#!/usr/bin/env python3
"""Derive Stage 35 from NASA TP-1337 Appendix C manufacturing coordinates.

Usage: python scripts/derive_stage35_truth.py <case-dir> [--verify-only]
The transcriptions below preserve all tabulated manufacturing section points.
Cubic interpolation is interpolating (zero smoothing), in both directions.
Manufacturing planar cuts and aerodynamic conical cuts are NOT interchangeable.
See geometry-checks.json for the reconstruction limitations and source repairs.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
from pathlib import Path

import numpy as np
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse, BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFill import BRepFill
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
from OCP.Geom import Geom_BSplineSurface, Geom_ConicalSurface, Geom_CylindricalSurface
from OCP.GeomAbs import GeomAbs_Circle
from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TopAbs import TopAbs_EDGE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.TopTools import TopTools_HSequenceOfShape, TopTools_ListOfShape
from scipy.interpolate import CubicSpline, make_interp_spline

# In each section: RAD, GAMMA degrees/minutes, LSP, HSP, final L; then HP HS.
# L=0,.1,... for rotors, L=0,.05,... for stators, plus final L.
# Units here inches, as explicitly stated in NASA TP-1337 Appendix C.
ROTOR = r"""
7.0000 39 39 1.1177 .1490 2.1593
.0099 .0099; .0076 .0522; .0161 .0852; .0246 .1161; .0332 .1448; .0418 .1712; .0505 .1955; .0593 .2180; .0684 .2380; .0775 .2550; .0856 .2685; .0922 .2777; .0968 .2824; .0993 .2824; .0996 .2775; .0974 .2674; .0926 .2517; .0848 .2290; .0735 .2011; .0584 .1645; .0387 .1183; .0136 .0596; .0116 .0116
7.2000 41 22 1.1191 .1245 2.1693
.0096 .0096; .0060 .0481; .0126 .0775; .0191 .1049; .0256 .1302; .0321 .1533; .0386 .1744; .0450 .1935; .0514 .2105; .0581 .2254; .0644 .2373; .0688 .2452; .0720 .2488; .0737 .2481; .0737 .2430; .0718 .2333; .0679 .2188; .0619 .1991; .0535 .1737; .0425 .1421; .0287 .1033; .0115 .0559; .0109 .0109
7.4790 43 39 1.1202 .0972 2.1798
.0091 .0091; .0040 .0432; .0083 .0685; .0124 .0918; .0166 .1132; .0206 .1326; .0246 .1501; .0285 .1657; .0324 .1793; .0362 .1910; .0398 .2006; .0430 .2072; .0450 .2099; .0458 .2088; .0456 .2040; .0442 .1952; .0416 .1825; .0377 .1655; .0324 .1442; .0258 .1181; .0176 .0870; .0078 .0503; .0101 .0101
7.7500 45 56 1.1220 .0752 2.1872
.0086 .0086; .0024 .0388; .0048 .0603; .0071 .0801; .0093 .0981; .0115 .1144; .0136 .1290; .0156 .1418; .0176 .1528; .0195 .1622; .0215 .1699; .0231 .1750; .0241 .1772; .0246 .1762; .0245 .1719; .0236 .1642; .0220 .1532; .0198 .1388; .0169 .1208; .0133 .0993; .0091 .0740; .0042 .0448; .0093 .0093
8.0000 47 56 1.1255 .0611 2.1907
.0082 .0082; .0021 .0355; .0040 .0545; .0057 .0719; .0072 .0878; .0084 .1020; .0095 .1147; .0105 .1258; .0114 .1354; .0119 .1432; .0123 .1494; .0132 .1542; .0135 .1560; .0132 .1546; .0127 .1504; .0119 .1435; .0109 .1336; .0095 .1209; .0078 .1052; .0061 .0866; .0041 .0649; .0019 .0403; .0087 .0087
8.2500 50 17 1.1338 .0527 2.1908
.0078 .0078; .0014 .0318; .0027 .0480; .0039 .0630; .0049 .0766; .0058 .0894; .0066 .1007; .0073 .1106; .0078 .1196; .0086 .1275; .0094 .1345; .0095 .1389; .0095 .1412; .0096 .1409; .0092 .1378; .0085 .1318; .0076 .1230; .0066 .1115; .0054 .0972; .0041 .0801; .0027 .0602; .0012 .0374; .0081 .0081
8.5000 52 25 1.1323 .0421 2.1907
.0074 .0074; -.0001 .0282; -.0002 .0416; -.0002 .0541; -.0002 .0656; -.0001 .0762; .0001 .0859; .0003 .0947; .0007 .1025; .0013 .1097; .0020 .1162; .0028 .1210; .0036 .1244; .0042 .1252; .0044 .1231; .0043 .1184; .0041 .1109; .0036 .1008; .0030 .0881; .0023 .0728; .0015 .0548; .0007 .0342; .0075 .0075
8.7500 54 31 1.1400 .0338 2.1895
.0070 .0070; -.0005 .0251; -.0010 .0363; -.0015 .0468; -.0020 .0565; -.0023 .0655; -.0025 .0738; -.0027 .0813; -.0026 .0882; -.0024 .0943; -.0019 .0999; -.0012 .1049; -.0003 .1091; .0004 .1109; .0009 .1099; .0012 .1064; .0013 .1003; .0013 .0916; .0012 .0804; .0011 .0666; .0008 .0503; .0004 .0314; .0068 .0068
9.0000 56 10 1.1345 .0257 2.1972
.0065 .0065; -.0016 .0223; -.0031 .0316; -.0045 .0404; -.0056 .0485; -.0064 .0561; -.0070 .0631; -.0074 .0696; -.0075 .0755; -.0073 .0809; -.0066 .0859; -.0058 .0903; -.0046 .0942; -.0030 .0968; -.0020 .0968; -.0010 .0942; -.0004 .0892; .0000 .0818; .0002 .0720; .0003 .0600; .0003 .0457; .0001 .0293; .0062 .0062
9.2500 57 51 1.1245 .0159 2.1925
.0061 .0061; -.0028 .0197; -.0055 .0272; -.0078 .0342; -.0099 .0407; -.0116 .0467; -.0129 .0523; -.0138 .0573; -.0143 .0620; -.0143 .0662; -.0139 .0700; -.0133 .0735; -.0116 .0769; -.0095 .0794; -.0075 .0806; -.0057 .0795; -.0042 .0760; -.0029 .0704; -.0019 .0626; -.0011 .0526; -.0005 .0404; -.0001 .0259; .0056 .0056
9.6100 60 51 1.1194 .0005 2.2070
.0055 .0055; -.0041 .0156; -.0082 .0201; -.0119 .0242; -.0151 .0279; -.0180 .0313; -.0204 .0344; -.0223 .0372; -.0237 .0397; -.0246 .0421; -.0249 .0443; -.0244 .0465; -.0231 .0486; -.0215 .0508; -.0198 .0531; -.0158 .0554; -.0129 .0561; -.0102 .0539; -.0077 .0494; -.0056 .0428; -.0036 .0340; -.0018 .0229; .0000 .0097; .0047 .0047
9.9400 65 40 1.0983 -.0210 2.2827
.0051 .0051; -.0063 .0102; -.0125 .0098; -.0184 .0093; -.0239 .0086; -.0289 .0079; -.0333 .0071; -.0371 .0065; -.0403 .0060; -.0428 .0058; -.0446 .0058; -.0454 .0066; -.0450 .0084; -.0437 .0109; -.0420 .0136; -.0397 .0162; -.0363 .0188; -.0321 .0212; -.0276 .0224; -.0230 .0214; -.0181 .0188; -.0125 .0151; -.0060 .0108; .0035 .0035
"""
STATOR = r"""
7.4100 22 32 .7517 .0910 1.4963
.0045 .0045; .0095 .0245; .0194 .0401; .0287 .0546; .0374 .0680; .0454 .0803; .0528 .0916; .0595 .1019; .0657 .1111; .0712 .1194; .0761 .1267; .0803 .1329; .0838 .1379; .0865 .1418; .0883 .1443; .0893 .1455; .0895 .1455; .0888 .1443; .0873 .1417; .0849 .1379; .0816 .1328; .0774 .1264; .0724 .1187; .0664 .1096; .0595 .0992; .0517 .0874; .0429 .0741; .0331 .0594; .0223 .0432; .0105 .0254; .0045 .0045
7.6000 21 50 .7607 .0910 1.5128
.0046 .0046; .0093 .0250; .0189 .0409; .0280 .0557; .0364 .0694; .0442 .0820; .0513 .0935; .0578 .1039; .0636 .1132; .0689 .1216; .0735 .1289; .0774 .1351; .0807 .1402; .0832 .1440; .0849 .1466; .0858 .1479; .0860 .1480; .0854 .1468; .0839 .1444; .0817 .1407; .0787 .1358; .0749 .1296; .0702 .1221; .0648 .1133; .0584 .1032; .0512 .0917; .0432 .0788; .0342 .0645; .0244 .0487; .0136 .0315; .0019 .0127; .0045 .0045
7.7500 21 20 .7677 .0911 1.5259
.0046 .0046; .0091 .0253; .0186 .0416; .0274 .0566; .0356 .0705; .0432 .0833; .0501 .0949; .0564 .1055; .0620 .1150; .0671 .1234; .0715 .1307; .0752 .1370; .0783 .1421; .0806 .1459; .0823 .1485; .0832 .1499; .0833 .1501; .0827 .1490; .0814 .1467; .0793 .1431; .0765 .1383; .0729 .1323; .0685 .1249; .0634 .1163; .0575 .1064; .0508 .0951; .0432 .0825; .0349 .0685; .0257 .0531; .0157 .0362; .0048 .0178; .0046 .0046
8.0000 20 37 .7792 .0912 1.5478
.0047 .0047; .0087 .0258; .0178 .0425; .0262 .0580; .0341 .0722; .0413 .0853; .0479 .0973; .0538 .1080; .0592 .1177; .0639 .1263; .0680 .1338; .0715 .1401; .0743 .1453; .0765 .1493; .0780 .1520; .0788 .1535; .0790 .1538; .0785 .1529; .0773 .1508; .0755 .1475; .0729 .1429; .0697 .1371; .0658 .1300; .0612 .1217; .0559 .1121; .0498 .1012; .0431 .0889; .0356 .0754; .0275 .0604; .0185 .0440; .0089 .0262; .0046 .0046
8.2500 20 4 .7904 .0921 1.5698
.0047 .0047; .0083 .0264; .0171 .0436; .0252 .0595; .0327 .0740; .0396 .0877; .0459 .0999; .0516 .1110; .0566 .1210; .0611 .1298; .0650 .1375; .0683 .1440; .0710 .1494; .0730 .1535; .0745 .1564; .0753 .1581; .0755 .1586; .0751 .1579; .0741 .1560; .0724 .1528; .0701 .1485; .0672 .1429; .0637 .1361; .0595 .1280; .0547 .1186; .0493 .1080; .0432 .0960; .0364 .0828; .0290 .0681; .0210 .0521; .0123 .0347; .0029 .0158; .0047 .0047
8.5000 19 40 .8014 .0934 1.5919
.0048 .0048; .0080 .0271; .0164 .0448; .0241 .0612; .0313 .0763; .0380 .0902; .0440 .1029; .0495 .1144; .0544 .1246; .0587 .1337; .0624 .1417; .0656 .1485; .0682 .1541; .0702 .1585; .0716 .1617; .0725 .1636; .0728 .1643; .0725 .1638; .0716 .1621; .0701 .1592; .0681 .1551; .0654 .1497; .0622 .1431; .0584 .1352; .0541 .1261; .0491 .1156; .0435 .1039; .0373 .0908; .0306 .0764; .0232 .0606; .0153 .0434; .0067 .0248; .0048 .0048
8.7500 19 15 .8122 .0942 1.6140
.0048 .0048; .0075 .0276; .0154 .0458; .0228 .0626; .0296 .0781; .0359 .0924; .0416 .1054; .0468 .1171; .0514 .1277; .0555 .1371; .0591 .1453; .0621 .1524; .0646 .1582; .0665 .1628; .0679 .1662; .0688 .1684; .0691 .1693; .0689 .1691; .0682 .1676; .0669 .1649; .0651 .1610; .0628 .1559; .0599 .1495; .0565 .1419; .0526 .1330; .0481 .1229; .0431 .1114; .0375 .0986; .0314 .0845; .0248 .0690; .0176 .0521; .0098 .0337; .0015 .0139; .0048 .0048
9.0000 19 0 .8221 .0962 1.6363
.0049 .0049; .0072 .0284; .0148 .0472; .0218 .0647; .0284 .0808; .0344 .0955; .0399 .1090; .0449 .1212; .0494 .1322; .0533 .1419; .0568 .1505; .0598 .1578; .0622 .1639; .0642 .1688; .0656 .1724; .0665 .1748; .0669 .1760; .0669 .1760; .0663 .1747; .0652 .1722; .0636 .1685; .0615 .1636; .0589 .1574; .0558 .1500; .0522 .1413; .0481 .1313; .0434 .1200; .0383 .1074; .0327 .0934; .0265 .0781; .0199 .0613; .0127 .0431; .0050 .0234; .0049 .0049
9.4000 18 33 .8375 .0976 1.6719
.0050 .0050; .0064 .0295; .0132 .0492; .0196 .0674; .0255 .0843; .0309 .0997; .0359 .1138; .0404 .1266; .0445 .1381; .0481 .1482; .0513 .1571; .0540 .1648; .0563 .1712; .0582 .1764; .0596 .1804; .0605 .1831; .0610 .1846; .0611 .1849; .0607 .1840; .0598 .1818; .0586 .1785; .0569 .1739; .0547 .1681; .0521 .1610; .0491 .1527; .0456 .1431; .0418 .1322; .0374 .1200; .0327 .1065; .0275 .0916; .0218 .0754; .0158 .0577; .0093 .0385; .0024 .0179; .0050 .0050
9.5520 18 27 .8433 .0983 1.6857
.0050 .0050; .0062 .0299; .0127 .0500; .0188 .0687; .0245 .0858; .0297 .1015; .0345 .1159; .0388 .1289; .0428 .1405; .0463 .1509; .0493 .1600; .0520 .1677; .0542 .1742; .0560 .1795; .0574 .1836; .0583 .1864; .0589 .1881; .0590 .1885; .0587 .1877; .0579 .1857; .0568 .1824; .0552 .1780; .0532 .1723; .0508 .1654; .0480 .1572; .0448 .1479; .0412 .1371; .0371 .1251; .0327 .1117; .0278 .0970; .0225 .0809; .0168 .0634; .0107 .0444; .0042 .0239; .0051 .0051
"""

# TP-1338 Table III: span from tip, RI RO, KIC KTC KOC, cone,
# TI TM TO, ZI ZMC ZTC ZO, aerodynamic chord and setting angle.
# Lengths are cm in the report; angles degrees.
ROTOR_ELEMENTS = """
0 25.248 24.511 62.55 62.99 53.21 -15.764 .025 .175 .025 .698 2.410 2.379 3.308 5.609 61.25
5 24.916 24.221 61.52 61.84 52.53 -14.327 .027 .187 .027 .635 2.351 2.345 3.354 5.608 60.14
10 24.571 23.931 60.55 60.74 51.87 -12.780 .028 .199 .028 .576 2.313 2.301 3.398 5.604 59.08
15 24.224 23.642 59.80 59.85 51.23 -11.326 .029 .212 .029 .529 2.268 2.242 3.438 5.599 58.17
30 23.163 22.772 58.34 57.74 48.54 -7.137 .032 .252 .032 .417 2.188 2.051 3.542 5.583 55.84
50 21.726 21.613 56.16 54.31 44.26 -1.890 .037 .305 .038 .280 2.133 1.896 3.701 5.572 52.30
70 20.221 20.454 53.70 49.53 39.16 3.545 .042 .361 .043 .129 2.045 1.749 3.884 5.574 47.75
85 19.019 19.584 52.28 47.30 33.31 8.150 .047 .408 .047 .058 1.992 1.715 4.007 5.594 44.71
90 18.596 19.294 52.00 46.85 30.96 9.887 .048 .425 .049 .037 1.967 1.646 4.046 5.605 43.65
95 18.158 19.005 51.82 46.50 28.36 11.763 .050 .443 .050 .017 1.940 1.579 4.082 5.621 42.56
100 17.780 18.715 51.69 46.24 25.70 12.787 .051 .458 .051 .000 1.915 1.520 4.118 5.622 41.50
"""
STATOR_ELEMENTS = """
0 24.262 24.011 34.52 23.62 2.52 -3.556 .026 .324 .026 4.598 6.524 5.884 8.644 4.273 18.48
5 23.993 23.752 34.59 23.74 2.54 -3.430 .025 .315 .025 4.608 6.527 5.888 8.630 4.250 18.56
10 23.737 23.524 34.67 23.86 2.57 -3.053 .025 .306 .025 4.617 6.530 5.892 8.618 4.227 18.66
15 23.479 23.294 34.81 23.99 2.59 -2.660 .025 .297 .025 4.628 6.533 5.898 8.607 4.205 18.77
30 22.685 22.593 35.09 24.31 2.80 -1.340 .025 .270 .025 4.662 6.544 5.913 8.571 4.136 19.08
50 21.607 21.656 35.72 24.93 3.11 .732 .024 .234 .024 4.711 6.555 5.936 8.523 4.046 19.66
70 20.506 20.708 36.43 25.74 3.44 3.104 .024 .200 .024 4.768 6.565 5.961 8.479 3.961 20.34
85 19.670 19.989 37.48 26.73 3.54 5.031 .023 .174 .023 4.818 6.572 5.992 8.443 3.899 21.13
90 19.387 19.747 37.85 27.15 3.57 5.719 .023 .166 .023 4.837 6.575 6.002 8.432 3.880 21.45
95 19.102 19.506 38.23 27.60 3.59 6.447 .023 .158 .023 4.856 6.577 6.013 8.420 3.861 21.78
100 18.821 19.238 38.62 28.05 3.62 6.725 .023 .150 .023 4.875 6.580 6.025 8.407 3.838 22.11
"""
HUB = (
    np.array(
        [
            [-22.86, 17.526],
            [-15.4, 17.526],
            [-7.62, 17.526],
            [-2.568, 17.539],
            [0, 17.780],
            [1.854, 18.255],
            [4.137, 18.714],
            [4.859, 18.821],
            [6.566, 19.035],
            [8.89, 19.279],
            [10.64, 19.380],
            [12.7, 19.431],
            [15.4, 19.431],
        ]
    )
    * 10
)
CASING = (
    np.array(
        [
            [-22.86, 25.654],
            [-15.4, 25.654],
            [-7.62, 25.654],
            [-2.568, 25.643],
            [0, 25.400],
            [0.632, 25.247],
            [1.854, 24.925],
            [1.974, 24.882],
            [3.282, 24.511],
            [4.445, 24.285],
            [4.859, 24.232],
            [6.538, 24.145],
            [8.628, 24.011],
            [8.890, 23.993],
            [10.64, 23.851],
            [12.7, 23.749],
            [15.4, 23.749],
        ]
    )
    * 10
)
CLEARANCE = 0.4
STATOR_GAP = 0.762
INNER = 150.0
ZMIN, ZMAX = -76.2, 154.0
FRONT, REAR = -2.0, 43.5
SHROUD_FRONT, SHROUD_REAR = 44.0, 90.0
AXIS = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))


def log(s):
    print(s, flush=True)


def entities(s, k):
    e = TopExp_Explorer(s, k)
    while e.More():
        yield e.Current()
        e.Next()


def volume(s):
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(s, p, 1e-8, False, False)
    return p.Mass()


def compound(shapes):
    b = BRep_Builder()
    c = TopoDS_Compound()
    b.MakeCompound(c)
    for s in shapes:
        b.Add(c, s)
    return c


def load_sections(text, step):
    lines = text.strip().splitlines()
    out = []
    for h, p in zip(lines[::2], lines[1::2]):
        rad, deg, minute, lsp, hsp, last = map(float, h.split())
        hs = np.array([[float(n) for n in pair.split()] for pair in p.split(";")])
        ls = np.r_[np.arange(len(hs) - 1) * step, last]
        assert np.all(np.diff(ls) > 0)
        out.append(
            {
                "radius": rad * 25.4,
                "stagger": deg + minute / 60,
                "lsp": lsp * 25.4,
                "hsp": hsp * 25.4,
                "l": ls * 25.4,
                "h": hs * 25.4,
            }
        )
    return out


def points(row, side):
    g = math.radians(row["stagger"])
    l = row["l"] - row["lsp"]
    h = row["h"][:, side] - row["hsp"]
    return np.column_stack(
        (np.full(len(l), row["radius"]), l * np.sin(g) + h * np.cos(g), l * np.cos(g) - h * np.sin(g))
    )


def interpolate_rows(rows, sign=1):
    # Common point-index parameter, with interpolated extra samples only in
    # the final source interval where row point counts differ. Every original
    # ordinate remains an exact tensor-interpolation point; no smoothing/fit.
    count = max(len(r["l"]) for r in rows)
    v = np.arange(count, dtype=float)
    radial = np.array([r["radius"] for r in rows])
    sides = []
    for side in range(2):
        data = []
        for r in rows:
            extra = count - len(r["l"])
            ls = np.r_[r["l"][:-1], np.linspace(r["l"][-2], r["l"][-1], extra + 2)[1:]]
            data.append(CubicSpline(r["l"], points(r, side))(ls))
        a = np.stack(data)
        a[:, :, 1] *= sign
        sides.append(a)
    return radial, v, sides


def arr(v, cls):
    a = cls(1, len(v))
    for i, x in enumerate(v, 1):
        a.SetValue(i, float(x) if cls == TColStd_Array1OfReal else int(x))
    return a


def knots(s):
    k, m = np.unique(s.t, return_counts=True)
    return arr(k, TColStd_Array1OfReal), arr(m, TColStd_Array1OfInteger)


def blade(rows, sign, zshift):
    u, v, xyz = interpolate_rows(rows, sign)
    # Linear span extensions permit endwall trimming; a small exposed root
    # strip remains beyond the original manufacturing-plane range (reported).
    ue = np.r_[u[0] - 4, u, u[-1] + 4]
    surfaces = []
    for a in xyz:
        a = np.concatenate(
            [a[:1] + (a[:1] - a[1:2]) * 4 / (u[1] - u[0]), a, a[-1:] + (a[-1:] - a[-2:-1]) * 4 / (u[-1] - u[-2])]
        )
        a[:, :, 2] += zshift
        sv = make_interp_spline(v, a, axis=1)
        su = make_interp_spline(ue, np.moveaxis(sv.c, 0, 1), axis=0)
        poles = TColgp_Array2OfPnt(1, su.c.shape[0], 1, su.c.shape[1])
        for i in range(su.c.shape[0]):
            for j in range(su.c.shape[1]):
                poles.SetValue(i + 1, j + 1, gp_Pnt(*su.c[i, j]))
        ku, mu = knots(su)
        kv, mv = knots(sv)
        surfaces.append(Geom_BSplineSurface(poles, ku, kv, mu, mv, 3, 3))
    sew = BRepBuilderAPI_Sewing(1e-6)
    for s in surfaces:
        sew.Add(BRepBuilderAPI_MakeFace(s, 1e-7).Face())
    for end in [ue[0], ue[-1]]:
        es = [BRepBuilderAPI_MakeEdge(s.UIso(float(end))).Edge() for s in surfaces]
        sew.Add(BRepFill.Face_s(*es))
    sew.Perform()
    shell = TopoDS.Shell_s(sew.SewedShape())
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    BRepLib.OrientClosedSolid_s(solid)
    assert BRepCheck_Analyzer(solid).IsValid(), "invalid untrimmed blade"
    return solid


def radius(table, z):
    return float(np.interp(z, table[:, 0], table[:, 1]))


def line(p, q):
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*p), gp_Pnt(*q)).Edge()


def ring(table, a, b, inner=INNER, offset=0, wall=None):
    zs = np.r_[a, table[(table[:, 0] > a) & (table[:, 0] < b), 0], b]
    outer = [(radius(table, z) + (offset if wall is None else wall), 0, z) for z in zs]
    ins = [(inner if wall is None else radius(table, z) + offset, 0, z) for z in zs[::-1]]
    ps = outer + ins
    wire = BRepBuilderAPI_MakeWire()
    for p, q in zip(ps, ps[1:] + ps[:1]):
        if np.linalg.norm(np.array(p) - q) > 1e-8:
            wire.Add(line(p, q))
    s = BRepPrimAPI_MakeRevol(BRepBuilderAPI_MakeFace(wire.Wire(), True).Face(), AXIS, 2 * math.pi).Shape()
    assert BRepCheck_Analyzer(s).IsValid()
    return s


def boolean(cls, a, b):
    o = cls(a, b)
    o.SetRunParallel(False)
    o.Build()
    assert o.IsDone()
    s = o.Shape()
    assert BRepCheck_Analyzer(s).IsValid(), cls.__name__
    return s


def pattern(hub, one, count):
    a = TopTools_ListOfShape()
    a.Append(hub)
    b = TopTools_ListOfShape()
    for i in range(count):
        t = gp_Trsf()
        t.SetRotation(AXIS, i * 2 * math.pi / count)
        b.Append(BRepBuilderAPI_Transform(one, t, True).Shape())
    o = BRepAlgoAPI_Fuse()
    o.SetArguments(a)
    o.SetTools(b)
    o.SetRunParallel(False)
    o.Build()
    assert o.IsDone()
    s = o.Shape()
    assert BRepCheck_Analyzer(s).IsValid()
    assert len(list(entities(s, TopAbs_SOLID))) == 1
    return s


def write_step(s, p):
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPControl_Writer()
    assert w.Transfer(s, STEPControl_AsIs) == IFSelect_RetDone
    assert w.Write(str(p)) == IFSelect_RetDone
    p.write_text(re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", "1970-01-01T00:00:00", p.read_text()))


def read_step(p):
    r = STEPControl_Reader()
    assert r.ReadFile(str(p)) == IFSelect_RetDone
    r.TransferRoots()
    return r.OneShape()


def write_stl(s, p):
    BRepMesh_IncrementalMesh(s, 0.05, False, 0.15, False)
    w = StlAPI_Writer()
    w.ASCIIMode = False
    assert w.Write(s, str(p))


def distance(a, b):
    d = BRepExtrema_DistShapeShape(a, b)
    assert d.IsDone()
    return d.Value()


def pshape(p):
    return BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()


def section_wires(shape, r):
    cyl = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), r)
    op = BRepAlgoAPI_Section(shape, cyl)
    assert op.IsDone()
    es, ws = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
    for e in entities(op.Shape(), TopAbs_EDGE):
        es.Append(e)
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(es, 1e-4, False, ws)
    return [ws.Value(i) for i in range(1, ws.Length() + 1)]


def write_csvs(truth, rotor, stator):
    for name, rows in [("rotor35", rotor), ("stator35", stator)]:
        with (truth / f"{name}-sections.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["section", "radius_mm", "setting_angle_deg", "LSP_mm", "HSP_mm", "L_mm", "HP_mm", "HS_mm"])
            for i, r in enumerate(rows):
                for l, hs in zip(r["l"], r["h"]):
                    w.writerow([i, r["radius"], r["stagger"], r["lsp"], r["hsp"], l, *hs])
    for name, data in [("rotor35", ROTOR_ELEMENTS), ("stator35", STATOR_ELEMENTS)]:
        with (truth / f"{name}-elements.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "percent_span_from_tip",
                    "inlet_radius_cm",
                    "outlet_radius_cm",
                    "inlet_metal_angle_deg",
                    "transition_metal_angle_deg",
                    "outlet_metal_angle_deg",
                    "cone_angle_deg",
                    "inlet_thickness_cm",
                    "max_thickness_cm",
                    "outlet_thickness_cm",
                    "inlet_z_cm",
                    "max_thickness_z_cm",
                    "transition_z_cm",
                    "outlet_z_cm",
                    "aerodynamic_chord_cm",
                    "setting_angle_deg",
                ]
            )
            w.writerows([l.split() for l in data.strip().splitlines()])
    with (truth / "stage35-flowpath.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["curve", "z_mm", "r_mm"])
        for name, tab in [("hub", HUB), ("casing", CASING)]:
            for z, r in tab:
                w.writerow([name, z, r])


def placement(rows):
    # Straight radial stacking line. Its axial translation is set by the
    # published inlet radius/z pairs, NOT by performance or fitting a blade.
    # At the root source section, enforce the tabulated z at its cylindrical LE radius.
    r = rows[0]
    p = points(r, 0)[0]
    return p


def planar_section_points(shape, z):
    op = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(0, 0, float(z)), gp_Dir(0, 0, 1)))
    assert op.IsDone()
    pts = []
    for e in entities(op.Shape(), TopAbs_EDGE):
        c = BRepAdaptor_Curve(TopoDS.Edge_s(e))
        for v in np.linspace(c.FirstParameter(), c.LastParameter(), 9):
            pts.append(c.Value(float(v)).Coord())
    return np.array(pts)


TRANSCRIPTION_CORRECTIONS = [
    {
        "source": "TP1337 PDF40 stator RAD8.2500 L=.1500 HP",
        "initial_transcription": 0.0255,
        "corrected": 0.0252,
        "unit": "inch",
        "basis": "independent enlarged raster review; printed value legible",
    },
    {
        "source": "TP1337 PDF42 stator RAD9.4000 L=1.6000 HS",
        "initial_transcription": 0.0386,
        "corrected": 0.0385,
        "unit": "inch",
        "basis": "independent enlarged raster review; printed value legible",
    },
    {
        "source": "TP1337 PDF42 stator RAD9.4000 L=1.6500 HS",
        "initial_transcription": 0.0178,
        "corrected": 0.0179,
        "unit": "inch",
        "basis": "independent enlarged raster review; printed value legible",
    },
    {
        "source": "TP1337 PDF42 stator RAD9.5520 final L",
        "initial_transcription": 1.6853,
        "corrected": 1.6857,
        "unit": "inch",
        "basis": "independent enlarged raster review; printed value legible",
    },
    {
        "source": "TP1337 PDF38 rotor RAD9.6100 L=.5000 HP",
        "initial_transcription": -0.0181,
        "corrected": -0.0180,
        "unit": "inch",
        "basis": "second independent enlarged raster review; printed value legible",
    },
]


def intersection(shape, surface):
    # This constructor performs the operation; calling Build again doubles work.
    op = BRepAlgoAPI_Section(shape, surface)
    assert op.IsDone(), "STEP section failed"
    return op.Shape()


def vertices(shape):
    return np.array([BRep_Tool.Pnt_s(TopoDS.Vertex_s(v)).Coord() for v in entities(shape, TopAbs_VERTEX)])


def cone_measure(section, alpha):
    vv = vertices(section)
    assert len(vv), "source cone missed blade"
    le, te = vv[vv[:, 2].argmin()], vv[vv[:, 2].argmax()]
    r1, r2 = np.linalg.norm(le[:2]), np.linalg.norm(te[:2])
    dtheta = abs(math.atan2(te[1], te[0]) - math.atan2(le[1], le[0]))
    beta = abs(math.sin(alpha)) * dtheta
    # Develop the cone. Published setting is relative to the angular midpoint
    # meridional generator, not the leading-edge generator.
    meridian = (te[2] - le[2]) / math.cos(alpha) * math.cos(beta / 2)
    circumferential = (r1 + r2) / abs(math.sin(alpha)) * math.sin(beta / 2)
    return le, te, math.hypot(meridian, circumferential), math.degrees(math.atan2(circumferential, meridian))


def conical_checks(truth, shapes):
    source, retained = [], []
    for name, table, offsets in [
        ("rotor", ROTOR_ELEMENTS, [(0, -0.6), (50, 0), (100, 0.6)]),
        ("stator", STATOR_ELEMENTS, [(0, -0.2), (50, 0), (100, 1.0)]),
    ]:
        raw = read_step(truth / f"{name}35-untrimmed-blade.step")
        tab = np.array([list(map(float, line.split())) for line in table.strip().splitlines()])
        cache = {}
        for e in tab:
            pct, ri = e[0], e[1] * 10
            zi, alpha = e[10] * 10, math.radians(e[6])
            cone = Geom_ConicalSurface(gp_Ax3(gp_Pnt(0, 0, zi), gp_Dir(0, 0, 1)), alpha, ri)
            rawsec = intersection(raw, cone)
            finalsec = intersection(shapes[name], cone)
            cache[pct] = (rawsec, finalsec)
            le, te, chord, angle = cone_measure(rawsec, alpha)
            fv = vertices(finalsec)
            fd = [float(np.linalg.norm(fv - p, axis=1).min()) if len(fv) else None for p in [le, te]]
            cerr, aerr = abs(chord / (e[14] * 10) - 1), abs(angle - e[15])
            source.append(
                {
                    "body": name,
                    "percent_span_from_tip": pct,
                    "source_chord_mm": e[14] * 10,
                    "measured_developed_chord_mm": chord,
                    "chord_error_rel": cerr,
                    "source_setting_angle_deg": e[15],
                    "measured_setting_angle_deg": angle,
                    "setting_angle_error_deg": aerr,
                    "chord_tolerance_rel": 0.005,
                    "setting_tolerance_deg": 0.3,
                    "diagnostic_blade_source_check_pass": cerr <= 0.005 and aerr <= 0.3,
                    "leading_edge_xyz_mm": le.tolist(),
                    "trailing_edge_xyz_mm": te.tolist(),
                    "finished_endpoint_distances_mm": fd,
                    "source_endpoints_retained_in_finished_body": all(x is not None and x <= 0.01 for x in fd),
                    "finished_endpoint_tolerance_mm": 0.01,
                }
            )
            log(f"{name} source cone {pct:g}%: chord error {cerr:.6%}, setting error {aerr:.6f}deg")
        for pct, offset in offsets:
            e = tab[tab[:, 0] == pct][0]
            ri, zi, alpha = e[1] * 10 + offset, e[10] * 10, math.radians(e[6])
            expected_chord = float(np.interp(ri, tab[::-1, 1] * 10, tab[::-1, 14] * 10))
            expected_angle = float(np.interp(ri, tab[::-1, 1] * 10, tab[::-1, 15]))
            span = float(np.interp(ri, tab[::-1, 1] * 10, tab[::-1, 0]))
            if offset == 0:
                rawsec, finalsec = cache[pct]
            else:
                cone = Geom_ConicalSurface(gp_Ax3(gp_Pnt(0, 0, zi), gp_Dir(0, 0, 1)), alpha, ri)
                rawsec, finalsec = intersection(raw, cone), intersection(shapes[name], cone)
            le, te, chord, angle = cone_measure(rawsec, alpha)
            fv = vertices(finalsec)
            endpoint_distances = [float(np.linalg.norm(fv - p, axis=1).min()) if len(fv) else None for p in [le, te]]
            sample_distances = []
            for edge in entities(rawsec, TopAbs_EDGE):
                c = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
                for t in np.linspace(c.FirstParameter(), c.LastParameter(), 33):
                    sample_distances.append(distance(pshape(c.Value(float(t)).Coord()), finalsec))
            cerr, aerr = abs(chord / expected_chord - 1), abs(angle - expected_angle)
            maximum = max(sample_distances)
            retained.append(
                {
                    "body": name,
                    "source_anchor_percent_span_from_tip": pct,
                    "cone_radial_offset_mm": offset,
                    "reference_cone_inlet_radius_mm": ri,
                    "reference_cone_inlet_z_mm": zi,
                    "reference_cone_angle_deg": e[6],
                    "equivalent_span_from_tip_pct": span,
                    "expected_chord_mm": expected_chord,
                    "measured_chord_mm": chord,
                    "relative_chord_error": cerr,
                    "expected_setting_angle_deg": expected_angle,
                    "measured_setting_angle_deg": angle,
                    "setting_angle_error_deg": aerr,
                    "chord_tolerance_rel": 0.005,
                    "setting_tolerance_deg": 0.3,
                    "contour_max_distance_to_finished_intersection_mm": maximum,
                    "contour_tolerance_mm": 0.01,
                    "contour_sample_count": len(sample_distances),
                    "finished_endpoint_distances_mm": endpoint_distances,
                    "finished_endpoint_tolerance_mm": 0.01,
                    "pass": cerr <= 0.005
                    and aerr <= 0.3
                    and maximum <= 0.01
                    and all(d is not None and d <= 0.01 for d in endpoint_distances),
                }
            )
            log(f"{name} retained {pct}% cone offset {offset:+g}mm: full contour distance {maximum:.3g}mm")
    return {
        "source": "NASA TP-1338 Table III; NASA TP-1337 Appendix C",
        "method": "OpenCascade intersections on exported STEP. Exact cone development; chord setting relative to angular midpoint meridional generator. Source comparisons use the diagnostic blade; finished endpoint distances explicitly record endwall removal.",
        "all_diagnostic_blade_checks_pass": all(r["diagnostic_blade_source_check_pass"] for r in source),
        "results": source,
    }, {
        "method": "Published anchor cones moved radially by explicit offsets to retain full finished contours. Expectations linearly interpolate Table III by shifted inlet radius. Every actual finished STEP intersection is checked against 33 samples per diagnostic section edge, plus actual endpoint vertices, to 0.01mm.",
        "all_checks_pass": all(r["pass"] for r in retained),
        "results": retained,
        "offset_selection_audit": {
            "initial_stator_tip_offset_mm": -0.1,
            "initial_contour_max_distance_mm": 2.085313603607132,
            "initial_full_contour_retained": False,
            "adopted_stator_tip_offset_mm": -0.2,
            "reason": "The source cone locally enters the piecewise casing despite retaining both endpoints. Moving the diagnostic cut inward retains its full contour; geometry and tolerances were unchanged.",
        },
    }


def hub_tip_check(shapes):
    # At z=0 the source flowpath has hub177.80/casing254.00mm =0.700.
    # Circular arcs between rotor blades measure the actual hub surface.
    measured = {}
    for name in ["rotor", "casing"]:
        sec = intersection(shapes[name], gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)))
        circles = []
        for edge in entities(sec, TopAbs_EDGE):
            c = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
            if c.GetType() == GeomAbs_Circle:
                circles.append(c.Circle().Radius())
        assert circles
        measured[name] = max(circles) if name == "rotor" else min(circles)
    expected = radius(HUB, 0) / radius(CASING, 0)
    observed = measured["rotor"] / measured["casing"]
    return {
        "source": "NASA TP-1338 Figure1 flowpath coordinates at z=0",
        "method": "Circular arcs from actual exported rotor and casing STEP axial cuts",
        "common_axial_plane_mm": 0,
        "source_hub_radius_mm": radius(HUB, 0),
        "source_tip_radius_mm": radius(CASING, 0),
        "measured_hub_radius_mm": measured["rotor"],
        "measured_tip_radius_mm": measured["casing"],
        "expected_ratio": expected,
        "measured_ratio": observed,
        "tolerance_abs": 1e-6,
        "pass": abs(observed - expected) <= 1e-6,
    }


def verify(truth, rows_by_name, shifts):
    shapes = {n: read_step(truth / f"{n}.step") for n in ["rotor", "stator", "hub_front", "hub_rear", "casing"]}
    bodies = {}
    for n, s in shapes.items():
        bodies[n] = {
            "valid": BRepCheck_Analyzer(s).IsValid(),
            "solids": len(list(entities(s, TopAbs_SOLID))),
            "closed_shells": all(BRep_Tool.IsClosed_s(x) for x in entities(s, TopAbs_SHELL)),
            "volume_mm3": volume(s),
        }
        log(f"{n}: {bodies[n]}")
    counts = {}
    for n, num in [("rotor", 36), ("stator", 46)]:
        wires = section_wires(shapes[n], 220)
        angles = []
        for wire in wires:
            g = GProp_GProps()
            BRepGProp.LinearProperties_s(wire, g)
            p = g.CentreOfMass()
            angles.append(math.degrees(math.atan2(p.Y(), p.X())) % 360)
        angles.sort()
        pitches = np.diff(np.r_[angles, angles[0] + 360])
        counts[n] = {
            "expected_count": num,
            "measured_count": len(wires),
            "all_closed": all(BRep_Tool.IsClosed_s(w) for w in wires),
            "expected_pitch_deg": 360 / num,
            "min_pitch_deg": float(pitches.min()),
            "max_pitch_deg": float(pitches.max()),
            "count_tolerance": 0,
            "pitch_tolerance_deg": 1e-5,
            "pass": len(wires) == num and max(abs(pitches - 360 / num)) < 1e-5,
        }
        log(f"{n}: {len(wires)} blades, pitch {pitches.min():.12f}..{pitches.max():.12f}deg")
    gap = distance(shapes["rotor"], shapes["casing"])
    log(f"Rotor/casing shortest distance {gap:.12f}mm")
    clearance_samples = []
    stator_gap_samples = []
    for z in np.linspace(8, 31, 13):
        pp = planar_section_points(shapes["rotor"], z)
        outer = float(np.linalg.norm(pp[:, :2], axis=1).max())
        observed = radius(CASING, z) - outer
        clearance_samples.append(
            {
                "z_mm": float(z),
                "tip_radius_mm": outer,
                "casing_radius_mm": radius(CASING, z),
                "radial_clearance_mm": observed,
            }
        )
        log(f"Rotor clearance at z={z:.3f}: {observed:.12f}mm")
    for z in np.linspace(51, 81, 13):
        pp = planar_section_points(shapes["stator"], z)
        inner = float(np.linalg.norm(pp[:, :2], axis=1).min())
        observed = inner - radius(HUB, z)
        stator_gap_samples.append(
            {
                "z_mm": float(z),
                "vane_inner_radius_mm": inner,
                "hub_radius_mm": radius(HUB, z),
                "radial_clearance_mm": observed,
            }
        )
        log(f"Stator clearance at z={z:.3f}: {observed:.12f}mm")
    # Measure original manufactured sections on exported untrimmed diagnostic
    # blade; finished blades legitimately lose root/tip material at endwalls.
    sections = []
    retained = []
    for n, rows in rows_by_name.items():
        raw = read_step(truth / f"{n}35-untrimmed-blade.step")
        sign = 1 if n == "stator" else -1
        for idx, r in enumerate(rows):
            actual = []
            for side in [0, 1]:
                pts = points(r, side)
                pts[:, 1] *= sign
                pts[:, 2] += shifts[n]
                ds = [distance(pshape(p), raw) for p in pts]
                actual.append(max(ds))
                for p, d in zip(pts, ds):
                    rr = math.hypot(p[0], p[1])
                    z = p[2]
                    if (
                        radius(HUB, z) + (0.762 if n == "stator" else 0.02)
                        < rr
                        < radius(CASING, z) - (0.42 if n == "rotor" else 0.02)
                    ):
                        retained.append(distance(pshape(p), shapes[n]))
            # Cut STEP with x=source radius and inspect its actual curve points.
            op = BRepAlgoAPI_Section(raw, gp_Pln(gp_Pnt(r["radius"], 0, 0), gp_Dir(1, 0, 0)))
            pts = []
            for e in entities(op.Shape(), TopAbs_EDGE):
                c = BRepAdaptor_Curve(TopoDS.Edge_s(e))
                for t in np.linspace(c.FirstParameter(), c.LastParameter(), 401):
                    pts.append(c.Value(float(t)).Coord())
            p = np.array(pts)
            g = math.radians(r["stagger"])
            v = np.array([0, sign * math.sin(g), math.cos(g)])
            q = p @ v
            # The published chord joins the common pressure/suction endpoints.
            # Measure those actual intersection vertices, independently of
            # silhouette extrema. Cubic interpolation can overshoot an endpoint.
            envelope = float(np.linalg.norm(p[np.argmax(q)] - p[np.argmin(q)]))
            vv = vertices(op.Shape())
            vq = vv @ v
            le, te = vv[np.argmin(vq)], vv[np.argmax(vq)]
            cv = te - le
            measured = float(np.linalg.norm(cv))
            expected = float(math.hypot(r["l"][-1], r["h"][-1, 0] - r["h"][0, 0]))
            angle = math.degrees(math.atan2(abs(cv[1]), cv[2]))
            expangle = r["stagger"] + math.degrees(math.atan2(r["h"][-1, 0] - r["h"][0, 0], r["l"][-1]))
            sections.append(
                {
                    "body": n,
                    "section": idx,
                    "source_radius_mm": r["radius"],
                    "source_planar_chord_mm": expected,
                    "measured_planar_chord_mm": measured,
                    "chord_definition": "Line between actual STEP intersection vertices at common pressure/suction endpoints",
                    "sampled_interpolated_envelope_chord_mm": envelope,
                    "envelope_chord_excess_rel": envelope / expected - 1,
                    "relative_chord_error": abs(measured / expected - 1),
                    "source_endpoint_chord_angle_deg": expangle,
                    "measured_endpoint_chord_angle_deg": angle,
                    "angle_error_deg": abs(angle - expangle),
                    "source_setting_angle_deg": r["stagger"],
                    "max_source_point_distance_mm": max(actual),
                    "chord_tolerance_rel": 0.005,
                    "stagger_tolerance_deg": 0.3,
                    "source_point_tolerance_mm": 0.02,
                    "pass": abs(measured / expected - 1) <= 0.005
                    and abs(angle - expangle) <= 0.3
                    and max(actual) <= 0.02,
                }
            )
            log(
                f"{n} manufacturing plane {idx}: chord error {abs(measured / expected - 1):.3g}, source distance {max(actual):.3g}mm"
            )
    hub_tip = hub_tip_check(shapes)
    conical, finished_sections = conical_checks(truth, shapes)
    identical = all(
        (truth / p.name).read_bytes() == p.read_bytes()
        for p in (truth.parent / "inputs").iterdir()
        if p.suffix in [".step", ".stl", ".csv"]
    )
    checks = {
        "valid_closed_single_solids": {
            "pass": all(x["valid"] and x["solids"] == 1 and x["closed_shells"] for x in bodies.values()),
            "tolerance": 0,
        },
        "blade_counts_and_pitch": {
            "pass": all(x["pass"] for x in counts.values()),
            "count_tolerance": 0,
            "pitch_tolerance_deg": 1e-5,
        },
        "manufacturing_section_chords_and_staggers": {
            "pass": all(x["pass"] for x in sections),
            "chord_tolerance_rel": 0.005,
            "stagger_tolerance_deg": 0.3,
        },
        "retained_source_points": {
            "pass": max(retained) < 0.02,
            "max_distance_mm": max(retained),
            "tolerance_mm": 0.02,
        },
        "input_copies_identical": {"pass": identical, "tolerance_bytes": 0},
        "rotor_radial_tip_clearance": {
            "pass": max(abs(x["radial_clearance_mm"] - CLEARANCE) for x in clearance_samples) < 0.01,
            "expected_mm": CLEARANCE,
            "tolerance_mm": 0.01,
        },
        "stator_radial_hub_clearance": {
            "pass": max(abs(x["radial_clearance_mm"] - STATOR_GAP) for x in stator_gap_samples) < 0.01,
            "expected_mm": STATOR_GAP,
            "tolerance_mm": 0.01,
        },
        "hub_tip_ratio": {"pass": hub_tip["pass"], "tolerance_abs": 1e-6},
        "aerodynamic_source_sections": {
            "pass": conical["all_diagnostic_blade_checks_pass"],
            "chord_tolerance_rel": 0.005,
            "stagger_tolerance_deg": 0.3,
        },
        "finished_hub_mid_tip_sections": {
            "pass": finished_sections["all_checks_pass"],
            "chord_tolerance_rel": 0.005,
            "stagger_tolerance_deg": 0.3,
            "contour_tolerance_mm": 0.01,
            "endpoint_tolerance_mm": 0.01,
        },
    }
    return {
        "source": "NASA TP-1337 Appendix C pp25–32 (PDF35–42); TP-1338 TableIII pp23–24 and Figure1 p66; NASA 20120012587 p2 clearance model",
        "frame": {
            "units": "mm",
            "axis": "+z downstream",
            "origin": "axis at published rotor hub leading-edge axial plane",
            "rotation": "+z right-handed",
            "stacking_z_mm": shifts,
        },
        "inferred_construction_parameters": {
            "source_status": "Evaluator closure or placement inference; not NASA as-built mechanical dimensions",
            "support_bore_radius_mm": INNER,
            "support_bore_diameter_mm": 2 * INNER,
            "casing_wall_thickness_mm": 10,
            "stator_shroud_liner_thickness_mm": 3,
            "solid_axial_limits_mm": [ZMIN, ZMAX],
            "rotor_hub_axial_limits_mm": [FRONT, REAR],
            "stator_shroud_axial_limits_mm": [SHROUD_FRONT, SHROUD_REAR],
            "stationary_front_hub_axial_limits_mm": [ZMIN, FRONT],
            "stationary_rear_hub_axial_limits_mm": [REAR, ZMAX],
            "rotor_and_stator_first_blade_stacking_azimuth_deg": 0,
            "straight_radial_stacking_translation_z_mm": shifts,
            "retained_rotor_root_span_extrapolation_approx_mm": 1.2,
            "retained_section_radial_offsets_mm_tip_mid_hub": {"rotor": [-0.6, 0, 0.6], "stator": [-0.2, 0, 1.0]},
        },
        "bodies": bodies,
        "blade_counts": counts,
        "manufacturing_sections": sections,
        "aerodynamic_source_sections": conical,
        "finished_hub_mid_tip_sections": finished_sections,
        "hub_tip_ratio": hub_tip,
        "rotor_casing_shortest_distance_mm": gap,
        "radial_clearance_design_mm": CLEARANCE,
        "stator_hub_radial_clearance_design_mm": STATOR_GAP,
        "hub_tip_ratio_source_leading_edges_at_different_z": 17.780 / 25.248,
        "acceptance": checks,
        "all_checks_pass": all(x["pass"] for x in checks.values()),
        "radial_clearance_samples": clearance_samples,
        "stator_hub_clearance_samples": stator_gap_samples,
        "table_repairs": [],
        "transcription_corrections": TRANSCRIPTION_CORRECTIONS,
        "limitations": [
            "The manufacturing planar section chord/setting checks are not claims of equivalence to the TableIII conical aerodynamic cuts.",
            "Manufacturing chord joins the tabulated endpoints; the interpolated silhouette envelope is separately reported. At rotor RAD9.6100in, close trailing-edge ordinates produce a cubic-interpolation envelope chord56.463042mm versus endpoint chord56.057804mm (+0.723%). No table value was altered or smoothing imposed to remove this interpolation feature.",
            "Exact0/100% source cones lose some contour to clearance/endwall trimming. Finished hub/mid/tip checks use nearby retained cones with explicit radial offsets and linearly interpolated TableIII expectations, with full contour retention verified on final STEP.",
            "A straight radial stacking line is inferred; AppendixC does not tabulate its absolute placement or mechanical support dimensions. Axial translations are tied to published inlet radius/axial coordinates.",
            "Internal support ring bore radius150mm (diameter300mm), casing wall10mm, stator liner3mm, support partition planes and finite axial endpoints are evaluator closures, not published hardware; every numerical value is listed in inferred_construction_parameters.",
            "All tabulated points are interpolated without smoothing. Root/tip extensions use linear extrapolation. The rotor leading-edge root retains about1.2mm radial-plane extension below the lowest manufacturing plane; its exact shape is not source-constrained.",
            "NASA APNASA clearance values describe a later CFD model; the 1978 reports do not state an as-tested clearance measurement or its uncertainty.",
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case_dir", type=Path)
    p.add_argument("--verify-only", action="store_true")
    a = p.parse_args()
    t = a.case_dir / "truth"
    i = a.case_dir / "inputs"
    t.mkdir(parents=True, exist_ok=True)
    i.mkdir(parents=True, exist_ok=True)
    rr = load_sections(ROTOR, 0.1)
    ss = load_sections(STATOR, 0.05)
    rows = {"rotor": rr, "stator": ss}
    shifts = {}
    for n, rs, el in [("rotor", rr, ROTOR_ELEMENTS), ("stator", ss, STATOR_ELEMENTS)]:
        p0 = placement(rs)
        tab = np.array([list(map(float, l.split())) for l in el.strip().splitlines()])
        radii = tab[::-1, 1] * 10
        zs = tab[::-1, 10] * 10
        shifts[n] = float(np.interp(math.hypot(p0[0], p0[1]), radii, zs) - p0[2])
    log(f"Inferred stacking axial translations mm: {shifts}")
    if not a.verify_only:
        write_csvs(t, rr, ss)
        shapes = {"hub_front": ring(HUB, ZMIN, FRONT), "hub_rear": ring(HUB, REAR, ZMAX)}
        shroud = ring(CASING, SHROUD_FRONT, SHROUD_REAR, offset=0, wall=3)
        casing = ring(CASING, ZMIN, ZMAX, wall=10)
        shapes["casing"] = boolean(BRepAlgoAPI_Cut, casing, shroud)
        for n, count in [("rotor", 36), ("stator", 46)]:
            log(f"Building {n} from {len(rows[n])} manufacturing sections")
            raw = blade(rows[n], 1 if n == "stator" else -1, shifts[n])
            write_step(raw, t / f"{n}35-untrimmed-blade.step")
            log(f"Trimming {n}")
            if n == "rotor":
                one = boolean(BRepAlgoAPI_Common, raw, ring(CASING, ZMIN, ZMAX, inner=0, offset=-CLEARANCE))
                support = ring(HUB, FRONT, REAR)
            else:
                one = boolean(BRepAlgoAPI_Common, raw, ring(CASING, SHROUD_FRONT, SHROUD_REAR, inner=0, offset=1.5))
                one = boolean(BRepAlgoAPI_Cut, one, ring(HUB, ZMIN, ZMAX, inner=0, offset=STATOR_GAP))
                support = shroud
            log(f"Pattern/fuse {count} {n} blades")
            shapes[n] = pattern(support, one, count)
        for n, s in shapes.items():
            log(f"Exporting {n}, volume {volume(s):.6f} mm3")
            write_step(s, t / f"{n}.step")
            write_stl(s, t / f"{n}.stl")
        write_step(compound(shapes.values()), t / "stage35-assembly.step")
        write_stl(compound(shapes.values()), t / "stage35-assembly.stl")
        geometry_names = [
            f"{name}.{ext}"
            for name in ["rotor", "stator", "hub_front", "hub_rear", "casing", "stage35-assembly"]
            for ext in ["step", "stl"]
        ]
        geometry_names += [
            "stage35-flowpath.csv",
            "rotor35-sections.csv",
            "stator35-sections.csv",
            "rotor35-elements.csv",
            "stator35-elements.csv",
        ]
        for name in geometry_names:
            shutil.copyfile(t / name, i / name)
    log("Verifying exported geometry")
    report = verify(t, rows, shifts)
    (t / "geometry-checks.json").write_text(json.dumps(report, indent=2, default=lambda x: x.item()) + "\n")
    log(json.dumps(report["acceptance"], indent=2, default=lambda x: x.item()))
    if not report["all_checks_pass"]:
        raise SystemExit("Geometry acceptance failed; inspect truth/geometry-checks.json")


if __name__ == "__main__":
    main()
