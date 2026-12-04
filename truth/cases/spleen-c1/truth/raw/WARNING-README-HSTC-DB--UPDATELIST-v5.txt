-----------------------------------------------------------------------------------
UPDATES IN DATABASE VERSION 2 - 25/11/2022

A mistake was found in the geometry of the SPLEEN C1 cascade contained in files:
SPLEENC1_Geometry_Airfoil_2D_CAD_v1.igs
SPLEENC1_Geometry_Airfoil_2D_CAD_v1.stp
SPLEENC1_Geometry_Airfoil_2D_CAD_v1.x_t

that were released in the first version of the database SPLEEN-HSTC-DB_v1.
In these files the geometry of the airfoil has a wrong stagger angle. 
The SPLEEN C1 coordinates provided in the file SPLEENC1_Geometry_Airfoil_2D_v1.xlsx 
is instead correct

PLEASE USE version 2 of the SPLEEN C1 CAD files (SPLEENC1_Geometry_Airfoil_2D_CAD_v2) 
provided in the new versions of the database. 

-----------------------------------------------------------------------------------
UPDATES IN DATABASE VERSION 3 - 16/06/2023

This version v3 contains measurement data of the SPLEEN C1 cascade with no upstream wake generator nor endwall cavity for injection, WITH wake generator and NO CAVITY and WITH wake generator and WITH CAVITY. 

QUASI-SHEAR STRESS MEASUREMENTS
Hot-film data has been added for blade measurements with and without wake generator, in the absence of cavity. 
Midspan data is time-resolved and the data is provided for each sensor in function of the wake generator phase. 
For 3D data, the mean quantity is provided in the presence of the wake generator. 
A follow-up version of the database will include time-resolved measurements at other locations than midspan for the nominal operating point.

PITCHWISE-AVERAGING in PLANE 06
In version 3, the mesh used for the pitchwise-average of the quantities measured with the five-hole probe L5HP at Plane 06 is reported. 
The pitchwise-averaged values are provided for different meshes.
An additional quantity was added to the experimental dataset. 
The pitchwise averaged structure is provided for different meshes used to interpolate the aero-thermodynamic quantities at Plane 06.
eg. "SPLEEN_C1_NC_St095_Re70_M090_PL06_L5HP_MeshOD_pa.xlsx"
Mesh nomenclatures are added to the file "SPLEEN-HSTC-DB-README_v3.xlsx"
A Structure containing the meshes is also included: "SPLEEN_C1_PL06_L5HP_MeshOD.xlsx"

TURBULENCE MEASUREMENTS BY HOT-WIRE ANEMOMETRY
Velocity and turbulence parameters measured at the cascade inlet by hot-wire anemometry have been updated. Measurements have been performed again using more advanced methods. 
A description of the new methodology is reported in file "SPLEEN-HSTC-DB-MeasurementTechniques_v6.pdf". 

!!! WARNING !!!
The spanwise distributions of turbulence intensity and integral length scales included in previous versions (v1 and v2) of the database should NOT be used nor considered. 
The user of the database should be aware that such measuraments are not robust in the investigated flow regime (very low density and compressible Mach numbers, hot-wire operating outside range of calibration) and are prone to large uncertainties and unphysical. 
For these reasons, such datasets have been removed from the latest version of the SPLEEN C1 database. 

NORMALIZATION OF NON-DIMENSIONAL DATA
A sub-section has been added to "SPLEEN-HSTC-DB-MeasurementTechniques_v6.pdf" that provides guidelines on how to use the database non-dimensional data and how to make data dimensional for further exploitation (for example, to determine physical dimensional pressures and temperature in CFD boundary conditions).

GEOMETRICAL FILES
A 2D CAD file with the meridional view of the test section for phase 3 of testing was included
A 3D CAD file with the cavity Aref geometry was included

FLOW CONDITIONS
File with the cascade operating flow conditions was updated to include flow conditions and stability of cases with wake generator and with and withoutn the purged cavity

LOCATION OF INSTRUMENTATION
The file containing the instrumentation location has been updated to correct errors in the position of the fast-reponse pressure sensors on the cascade passage endwall.

LIST OF ADDED/REMOVED MEASUREMENT DATA in version 3 with respect to precedent versions

1_SPLEENC1_NC_WGOFF:
Plane 02 XW01 was updated with data 
Blade PT was updated to correct wrong pressure side measurements provided in precedent versions for case M2is=0.80; Re2is=100k

2_SPLEENC1_NC_WGON:
Blade HF (time-resolved at midpsan and 3D time-averaged)
Blade PT
Endwall PT
Plane 01 endwall PT
Plane 02 C5HP
Plane 02 HW02
Plane 06 L5HP
Plane 06 endwall PT

3_SPLEENC1_CAR_WGON:
Blade HF (time-resolved at midpsan and 3D time-averaged)
Blade PT
Endwall PT
Plane 01 endwall PT
Plane 02 C5HP
Plane 03 PV4H
Plane 06 L5HP
Plane 06 endwall PT


-----------------------------------------------------------------------------------
UPDATES IN DATABASE VERSION 4 - 14/06/2024

The flow deviation and the pitch angle (gamma) at the outlet were simply averaged (arithmetic averaging) 
in previous versions.
The flow angles are now mass-averaged and provided in the "..._pa" files.

Document "SPLEENC1_MeasurementTechniques" has been updated to version v8. 
Section 4.2 has been added to detail the data reduction methodology employed for the FRV4HP. 
Section 4.5 has been added to describe methodology used to derive turbulent quantities with FRV4HP. 

GEOMETRY FILES
CAD 2D meridional cut of the cascade with cavity geometry Aref (CAR) (file "SPLEENC1_Geometry_TestSection_CAR_WG_Cut_CAD") was updated to version v2. 
In version 2, the diameter of the pipe connecting to the cavity plenum chamber is corrected to 8 mm.

LOCATION OF INSTRUMENTATION
The file containing the instrumentation location has been updated to correct wrong coordinates of the Endwall FR sensors
The coordinates of the blade hot-film sensors were incorrect in version 3 of the database. 
The document "SPLEENC1_InstrumentationPosition" reporting the sensor coordinates and data files have been updated accordingly.


LIST OF ADDED/REMOVED MEASUREMENT DATA in version 4 with respect to precedent versions (for details on the flow conditions, refer to ...\SPLEEN-HSTC-DB-README_v4.xlsx)

1_SPLEENC1_NC_WGOFF
Plane 02 XW01 was updated with results obtained with new methodology
Plane 02 FRV4HP_Turbulence
Plane 06 FRV4HP
Plane 06 FRV4HP_Turbulence
Blade FR
Endwall FR
Endwall HF

2_SPLEENC1_NC_WGON:
Plane 02 FRV4HP
Plane 02 FRV4HP_Turbulence
Plane 06 FRV4HP
Plane 06 FRV4HP_Turbulence
Blade FR
Endwall FR
Endwall HF

3_SPLEENC1_CAR_WGON:
Plane 03 FRV4HP
Plane 03 FRV4HP_Turbulence
Plane 06 FRV4HP
Plane 06 FRV4HP_Turbulence
Blade FR
Endwall FR


Blade HF measurements obtained WITH FLAT ENDWALL (no cavity) and WITHOUT WAKE GENERATOR 
(Steady inlet flow) were added for case SPLEENC1_NC_St000_Re65_M090 

Nomenclature of files in "...\Experimental_DataBase\1_SPLEENC1_NC_WGOFF\Blade\HF" was 
incorrect and has been corrected from SPLEEN_C1_NC_Stxxx_Rexx_Mxxx_Blade_FR_Sxxxx.xlsx 
to SPLEEN_C1_NC_Stxxx_Rexx_Mxxx_Blade_HF_Sxxxx.xlsx

Nomenclature of endwall measurements at Plane 01, Plane 03 and Plane 06 was inconsistent 
with remaining database and has been updated from “_PFRXXX_" to “_PXXX_"

Name of the folder for data obtained with C5HP during phase WITH CAVITY ENDWALL Aref and 
WITH WAKE GENERATOR (Unsteady inlet flow) was incorrect and has been updated from Area to 
Linear_Spanwise

Data obtained with Blade HF measurements during phase WITH FLAT ENDWALL (no cavity) 
and WITHOUT WAKE GENERATOR (Steady inlet flow) has been updated: issue with spanwise 
location of some sensors for the case of SPLEEN_C1_NC_St000_Re70_M090_Blade_HF_SXXXX

It was found that in the folder 
"...\Experimental_DataBase\2_SPLEENC1_NC_WGON\PL06\L5HP\Linear – Pitchwise" the file 
"SPLEEN_C1_NC_St091_Re70_M095_PL06_L5HP_s5000.xlsx" contained repeated data of the 
case "SPLEEN_C1_NC_St119_Re120_M070_PL06_L5HP_s5000.xlsx". The file has been corrected.

Issue was found in "...\Experimental_DataBase\2_SPLEENC1_NC_WGON\Blade\HF" and 
"...\Experimental_DataBase\3_SPLEENC1_CAR_WGON\Blade\HF": R-squared for case _Re70_M090 was incorrect. This has been corrected.

There was issue with order of sensors in data obtained with CAVITY ENDWALL and 
WITH WAKE GENERATOR (Unsteady inlet flow) for the case of PMFR=0.90%. The order has 
been corrected. Data is in folder "...\Experimental_DataBase\3_SPLEENC1_CAR_WGON\Blade\HF"

Spanwise traverse with HW02 during NC_WGON phase was added in 
"...\Experimental_DataBase\SPLEENC1_NC_WGON\PL02\HW02\Linear_Spanwise". 
New post-processing methodology was used to reduce data.

New measurements of the freestream turbulence in the absence of the wake generator and WITH and WITHOUT turbulence grid were taken with the hot-wire probe P-XW-01. 
The new data is added to folder:
“...\Experimental_DataBase\1_SPLEENC1_NC_WGOFF\PL02\XW01\...”. These datasets supersedes previous freestream turbulence measurements of version 3 of the database that have been removed in version 4 of the database.
The methodology used to estimate the turbulent quantities has been added to the "SPLEEN-HSTC-DB-MeasurementTechniques_v8.pdf" document.

-----------------------------------------------------------------------------------
UPDATES IN DATABASE VERSION 5 - 09/09/2024

We update turbulence measurements at the cascade inlet plane (Plane 02) obtained with the cross-wire hot-wire probe (XW01) under steady inlet flows with turbulence grid. The data concerned by the update are found at \Experimental_DataBase\1_SPLEENC1_NC_WGOFF\PL02\XW01\ 
The pitchwise and radialwise profiles of freestream turbulence intensity and integral length scale provided in version 4 of the database were polluted by outliers generated by a faulty data reduction. 


