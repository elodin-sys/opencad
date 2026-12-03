#!/usr/bin/env python3
"""Transcribe NASA TP-1338 Stage 35 100%-speed performance; never fit a map.

Usage: python scripts/transcribe_stage35_performance.py <case-dir>

Literal data read against scans: Table IV(a), printed p25/PDF p29;
Tables V(a-f), pp28-33/PDF32-37; VI(a-f), pp47-52/PDF51-56.
The report calls instrument limits 'estimated errors' (printed p3), and
supplies no coverage factor. Halving to standard uncertainty is the explicit
case/task convention, NOT a NASA claim of 95% coverage. Station 2 is inferred
from downstream probes; its unreported reconstruction uncertainty is excluded.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
from pathlib import Path
import sys
import yaml

SOURCE = 'NASA TP-1338 (Reid and Moore, 1978)'
P_REF, T_REF, GAMMA = 101300.0, 288.2, 1.4
U_MDOT, U_P1, U_P3, U_T, U_ANGLE, U_RPM = .15, 50., 850., .3, .5, 15.
# reading, orifice kg/s, rpm, speed %, rotor PR,TR,eta, stator PR,TR, stage PR,TR,eta
MAP = [
 (4004,20.95,17220.2,100.2,1.738,1.198,.865,.986,1.000,1.714,1.198,.841),
 (3978,20.82,17119.1, 99.6,1.875,1.226,.872,.982,1.000,1.842,1.225,.845),
 (3977,20.48,17125.1, 99.6,1.955,1.245,.863,.974,1.000,1.905,1.244,.827),
 (3974,20.13,17196.8,100.0,1.985,1.254,.853,.968,1.000,1.922,1.253,.810),
 (3976,18.20,17218.5,100.2,2.036,1.277,.812,.945,1.001,1.923,1.279,.737),
 (3975,19.54,17224.5,100.2,2.014,1.263,.841,.959,1.000,1.932,1.263,.786),
]
# rotor PR,TR,eta,exit angle,inlet T0 K,inlet P0 N/cm2,
# stator PR,TR,exit angle,inlet T0 K,inlet P0 N/cm2; RP1..9 tip to hub.
PROFILES = {
4004: [
 (1.657,1.194,.799,35.4,288.9,9.92,.969,1.,11.1,345.1,16.44),
 (1.669,1.198,.794,34.8,288.1,10.13,.984,1.,10.4,345.3,16.91),
 (1.692,1.195,.831,34.3,288.1,10.14,.988,1.,10.2,344.3,17.16),
 (1.710,1.193,.859,34.5,288.5,10.13,.991,1.,9.7,344.1,17.33),
 (1.767,1.203,.872,36.3,287.9,10.15,.987,1.,10.9,346.3,17.94),
 (1.798,1.203,.900,37.0,288.1,10.15,.987,1.,11.6,346.5,18.25),
 (1.751,1.193,.899,37.3,288.2,10.15,.985,1.,10.7,343.8,17.78),
 (1.737,1.195,.878,37.8,287.9,10.15,.981,1.,9.5,343.9,17.64),
 (1.743,1.201,.855,38.9,288.0,10.12,.970,1.,9.3,345.9,17.63),
],
3978: [
 (1.819,1.233,.799,42.4,288.8,9.91,.968,1.,11.8,356.1,18.03),
 (1.817,1.234,.797,41.6,288.1,10.14,.979,1.,11.1,355.5,18.42),
 (1.836,1.227,.835,40.2,288.2,10.14,.984,1.,11.0,353.7,18.61),
 (1.849,1.220,.870,39.7,288.4,10.13,.990,1.,10.8,352.0,18.73),
 (1.896,1.231,.867,42.0,287.9,10.15,.986,1.,12.1,354.5,19.24),
 (1.923,1.228,.901,42.1,287.9,10.15,.981,1.,12.5,353.6,19.52),
 (1.882,1.214,.927,41.4,288.3,10.15,.980,1.,11.1,349.8,19.11),
 (1.877,1.216,.912,41.9,288.0,10.15,.975,1.,11.4,350.3,19.05),
 (1.899,1.225,.893,43.2,288.1,10.12,.964,1.,12.7,352.9,19.22),
],
3977: [
 (1.929,1.259,.797,46.4,288.8,9.92,.966,1.,12.3,363.7,19.13),
 (1.921,1.258,.795,45.5,288.2,10.14,.972,1.,11.7,362.5,19.47),
 (1.939,1.254,.821,44.4,288.1,10.14,.978,1.,12.0,361.2,19.66),
 (1.953,1.246,.858,43.7,288.2,10.13,.983,1.,12.1,359.0,19.78),
 (1.967,1.248,.862,45.1,288.1,10.15,.979,1.,13.0,359.4,19.97),
 (1.981,1.242,.891,45.1,288.0,10.15,.968,1.,13.1,357.7,20.12),
 (1.938,1.227,.918,44.2,288.2,10.15,.971,1.,11.7,353.6,19.68),
 (1.940,1.229,.911,44.6,288.2,10.15,.966,1.,12.1,354.1,19.70),
 (1.965,1.236,.901,45.6,288.2,10.12,.957,1.,13.4,356.3,19.88),
],
3974: [
 (1.980,1.275,.783,48.7,288.8,9.93,.963,1.,12.8,368.4,19.66),
 (1.967,1.274,.779,47.7,287.9,10.13,.965,1.,12.4,366.6,19.93),
 (1.980,1.268,.804,46.7,288.2,10.14,.972,1.,12.7,365.4,20.07),
 (1.987,1.257,.843,45.5,288.4,10.12,.978,1.,12.9,362.4,20.11),
 (1.996,1.255,.856,46.2,288.1,10.15,.971,1.,13.2,361.6,20.26),
 (2.002,1.246,.890,46.4,288.1,10.15,.962,1.,13.2,359.1,20.32),
 (1.956,1.234,.904,45.8,287.9,10.16,.966,1.,12.1,355.2,19.86),
 (1.959,1.235,.901,46.1,287.8,10.15,.962,1.,12.9,355.5,19.89),
 (1.987,1.241,.901,46.0,288.1,10.12,.951,1.,14.1,357.4,20.12),
],
3976: [
 (2.062,1.324,.708,58.5,288.9,9.97,.948,1.,16.0,382.6,20.56),
 (2.031,1.316,.710,57.2,288.6,10.13,.944,1.,14.5,379.8,20.57),
 (2.039,1.310,.729,55.8,288.7,10.12,.943,1.,13.5,378.0,20.64),
 (2.048,1.291,.781,53.0,288.5,10.11,.945,1.,12.4,372.5,20.71),
 (2.043,1.276,.822,51.3,288.1,10.14,.946,1.,12.9,367.5,20.72),
 (2.031,1.259,.867,49.9,287.9,10.16,.944,1.,13.7,362.4,20.64),
 (1.998,1.247,.885,48.8,287.7,10.16,.949,1.,13.8,358.8,20.30),
 (2.017,1.248,.894,48.4,287.5,10.16,.941,1.,14.9,358.9,20.49),
 (2.051,1.251,.907,48.1,287.6,10.14,.929,1.,15.9,359.8,20.80),
],
3975: [
 (2.013,1.295,.751,52.2,288.5,9.95,.960,1.,14.0,373.5,20.03),
 (2.002,1.290,.756,51.1,288.0,10.13,.957,1.,13.4,371.6,20.28),
 (2.014,1.284,.781,49.9,288.3,10.13,.961,1.,13.9,370.0,20.41),
 (2.026,1.270,.827,48.2,288.5,10.12,.967,1.,13.2,366.5,20.50),
 (2.022,1.264,.845,48.3,288.1,10.15,.960,1.,13.4,364.1,20.53),
 (2.019,1.251,.886,47.8,288.1,10.15,.955,1.,13.2,360.4,20.50),
 (1.977,1.240,.898,47.1,287.8,10.15,.960,1.,12.6,356.8,20.08),
 (1.989,1.241,.901,47.3,287.8,10.16,.954,1.,13.6,357.1,20.24),
 (2.024,1.246,.906,47.3,288.0,10.13,.943,1.,14.6,358.8,20.50),
]}
SPAN_FROM_TIP = [5,10,15,30,50,70,85,90,95]
R_ROTOR_IN = [24.915,24.572,24.224,23.162,21.725,20.221,19.020,18.595,18.158]
R_ROTOR_OUT = [24.221,23.932,23.642,22.771,21.613,20.455,19.583,19.294,19.004]
R_STATOR_IN = [23.993,23.736,23.480,22.685,21.608,20.505,19.670,19.388,19.103]
R_STATOR_OUT = [23.752,23.523,23.294,22.593,21.656,20.709,19.990,19.746,19.505]
LABELS = {4004:'maximum measured flow (choke proxy)',3978:'peak efficiency',3976:'near stall'}
ALIASES = {4004:'choke',3978:'peak-efficiency',3976:'near-stall'}


def efficiency(pr, tr):
    return (pr ** ((GAMMA-1)/GAMMA)-1)/(tr-1)


def uncertainties(pr, tr, p1=P_REF, t1=T_REF):
    # No sqrt(N) reduction: instrument limits include systematic calibration.
    u_pr = math.hypot(U_P3, pr*U_P1)/p1
    u_tr = U_T*math.hypot(1,tr)/t1
    k = (GAMMA-1)/GAMMA
    d_pr = k*pr**(k-1)/(tr-1)
    d_tr = efficiency(pr,tr)/(tr-1)
    return {'total_pressure_ratio':round(u_pr,8),'total_temperature_ratio':round(u_tr,8),
            'isentropic_efficiency':round(math.hypot(d_pr*u_pr,d_tr*u_tr),8)}


def write_csv(path, rows):
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('case_dir',type=Path); case=ap.parse_args().case_dir
    truth=case/'truth'; raw=truth/'raw'; truth.mkdir(parents=True,exist_ok=True); raw.mkdir(exist_ok=True)
    if not (raw/'NASA-TP-1338.pdf').is_file():
        raise FileNotFoundError('Pinned NASA-TP-1338.pdf is required')
    points=[]; map_errors=[]; profile_errors=[]; profile_refs={}; max_profile_sigma=0.
    for reading,mdot,rpm,pct,rpr,rtr,reta,spr,str_,pr,tr,eta in sorted(MAP,key=lambda r:-r[1]):
        rcheck=efficiency(rpr,rtr); check=efficiency(pr,tr)
        map_errors.extend([abs(reta-rcheck),abs(eta-check)])
        p={'reading':reading,'mass_flow_kg_s':mdot,'corrected_speed_rpm':rpm,'percent_design_speed':pct,
           'total_pressure_ratio':pr,'total_temperature_ratio':tr,'isentropic_efficiency':eta,
           'efficiency_from_ratios':round(check,8),
           'rotor':{'total_pressure_ratio':rpr,'total_temperature_ratio':rtr,'isentropic_efficiency':reta,
                    'efficiency_from_ratios':round(rcheck,8),'uncertainty_1sigma':uncertainties(rpr,rtr)},
           'stator':{'total_pressure_ratio':spr,'total_temperature_ratio':str_},
           'uncertainty_1sigma':{'mass_flow_kg_s':U_MDOT,'corrected_speed_rpm':U_RPM,**uncertainties(pr,tr)},
           'source':'TP-1338 Table IV(a), printed p25 / PDF p29'}
        if reading in LABELS: p['label']=LABELS[reading]
        points.append(p)
        rotor_rows=[]; stator_rows=[]; exit_rows=[]
        for i,v in enumerate(PROFILES[reading]):
            rp,rt,re,ra,t1,p1,sp,st,sa,t2,p2=v
            stage_pr=rp*sp; stage_tr=rt*st
            profile_errors.append(abs(efficiency(rp,rt)-re))
            base={'span_pct':100-SPAN_FROM_TIP[i]}
            ur=uncertainties(rp,rt,p1*1e4,t1)
            ue=uncertainties(stage_pr,stage_tr,p1*1e4,t1)
            max_profile_sigma=max(max_profile_sigma,ue['total_pressure_ratio'])
            rotor_rows.append({**base,'total_pressure_ratio':rp,'total_temperature_ratio':rt,
                'absolute_flow_angle_deg':ra,'adiabatic_efficiency':re,
                'efficiency_from_ratios':round(efficiency(rp,rt),8),'radius_in_mm':round(10*R_ROTOR_IN[i],3),
                'radius_out_mm':round(10*R_ROTOR_OUT[i],3),'inlet_total_pressure_pa':round(p1*1e4,1),
                'inlet_total_temperature_k':t1,'sigma_total_pressure_ratio':ur['total_pressure_ratio'],
                'sigma_total_temperature_ratio':ur['total_temperature_ratio'],
                'sigma_adiabatic_efficiency':ur['isentropic_efficiency']})
            stator_rows.append({**base,'total_pressure_ratio':sp,'total_temperature_ratio':st,
                'absolute_flow_angle_deg':sa,'radius_in_mm':round(10*R_STATOR_IN[i],3),
                'radius_out_mm':round(10*R_STATOR_OUT[i],3),'inlet_total_pressure_pa':round(p2*1e4,1),
                'inlet_total_temperature_k':t2})
            exit_rows.append({**base,'total_pressure_ratio':round(stage_pr,8),'total_temperature_ratio':round(stage_tr,8),
                'absolute_flow_angle_deg':sa,'adiabatic_efficiency':round(efficiency(stage_pr,stage_tr),8),
                'radius_at_stator_te_mm':round(10*R_STATOR_OUT[i],3),
                'sigma_total_pressure_ratio':ue['total_pressure_ratio'],
                'sigma_total_temperature_ratio':ue['total_temperature_ratio'],
                'sigma_adiabatic_efficiency':ue['isentropic_efficiency']})
        for rows in (rotor_rows,stator_rows,exit_rows): rows.sort(key=lambda r:r['span_pct'])
        refs={}
        for name,rows in [('rotor',rotor_rows),('stator',stator_rows),('exit',exit_rows)]:
            path=f'{name}-reading-{reading}.csv';write_csv(truth/path,rows);refs[name]=f'truth/{path}'
        profile_refs[str(reading)]=refs
        if reading in ALIASES: write_csv(truth/f'exit-{ALIASES[reading]}.csv',exit_rows)
    doc={
      'source':f'{SOURCE}, overall performance Table IV(a); rotor/stator radial blade-element distributions Tables V(a-f),VI(a-f)',
      'source_pdf':'truth/raw/NASA-TP-1338.pdf','source_transcription':'truth/raw/stage35-performance-transcription.json',
      'definitions':
        'Corrected whole-annulus orifice mass flow; nominal 100% design-speed series, with actual corrected rpm retained. '
        'Stage ratios are station 3/station 1, rotor ratios reconstructed station 2/station 1. Total temperature is mass '
        'averaged. Total pressure is averaged by converting pressure ratios to isentropic temperature ratios, mass '
        'averaging, and converting back (energy averaging). Constant gamma=1.4 is used only for the reproducible '
        'efficiency consistency check, eta=(PR**(2/7)-1)/(TR-1); published tabulated eta is retained unchanged.',
      'reference_conditions':{'total_pressure_pa':P_REF,'total_temperature_k':T_REF,
        'source':'TP-1338 Appendix A, printed p10: 10.13 N/cm2 and 288.2 K (rounded standard-day definitions)'},
      'speed_rpm':17188.7,
      'uncertainty':{
        'source':'TP-1338 Instrumentation, printed p3 / PDF p7',
        'stated_limits':{'mass_flow_kg_s':.3,'rotative_speed_rpm':30.,'flow_angle_deg':1.,'temperature_k':.6,
                         'station1_total_pressure_pa':100.,'station1_static_pressure_pa':300.,
                         'station3_total_pressure_pa':1700.,'station3_static_pressure_pa':1000.},
        'interpretation':'The source calls these estimated errors and gives no confidence level. The case convention '
          'halves each stated limit to 1 sigma as requested; a 95% coverage claim is not attributed to NASA.',
        'one_sigma':{'mass_flow_kg_s':U_MDOT,'rotative_speed_rpm':U_RPM,'flow_angle_deg':U_ANGLE,'temperature_k':U_T,
                     'station1_total_pressure_pa':U_P1,'station1_static_pressure_pa':150.,
                     'station3_total_pressure_pa':U_P3,'station3_static_pressure_pa':500.},
        'propagation':'Independent inlet and outlet instrumental errors; u(PR)=sqrt(uPout**2+(PR*uPin)**2)/Pin; '
          'u(TR)=uT*sqrt(1+TR**2)/Tin; u(eta) from both first derivatives using eta recomputed from ratios. '
          'Overall ratios use rounded standard-day Pin=101300Pa,Tin=288.2K; radial values use local tabulated '
          'inlet pressure and temperature. No sqrt(N) reduction is made for repeated probe readings.',
        'rotor_limit':'Rotor station2 total pressure is the arithmetic mean of the three highest station3 pressures '
          'and its temperature is the station3 mass average, translated along design streamlines. The same station3 '
          'sensor limit is retained without sqrt(3) reduction. Reconstruction/model error and correlations are '
          'not quantified by the source and are not included.',
        'stage_profile_limit':'Stage radial PR/TR are products of tabulated rotor and stator ratios along matched '
          'RP streamlines. Shared intermediate P2/T2 cancel; propagate using station1/station3 limits, not '
          'independent rotor and stator errors. Tabulation rounding and streamline-translation uncertainty are not quantified.'},
      'points':points,
      'exit_profiles':{name:f'truth/exit-{name}.csv' for name in ALIASES.values()},
      'radial_profiles_by_reading':profile_refs,
      'profile_definition':'Tables V and VI publish nine radial positions per nominal100% point, transformed from '
        'station1/station3 surveys to blade edges along design streamlines; these are not unprocessed station3 '
        'survey radii. Original percent span runs from tip toward hub; CSV span_pct=100-source_span runs hub to tip. '
        'No endpoint extrapolation. Rotor CSV keeps published rotor efficiency; stator CSV keeps published stator '
        'ratios. Exit CSV stage ratios multiply corresponding rotor/stator ratios; its efficiency is DERIVED, '
        'not a separately tabulated measurement. Optional profile comparison belongs at stator trailing edge '
        'on corresponding design streamlines. The stator exit angle is relative to the local meridional direction.',
      'exit_profile_uncertainty_1sigma':{'total_pressure_ratio':max_profile_sigma,'absolute_flow_angle_deg':U_ANGLE,
        'note':'Every CSV has per-row propagated uncertainty; scalar PR above is conservative maximum across all readings.'},
      'transcription_repairs':[
        {'table':'V(b)','location':'reading3978, RP5 total-pressure ratio','text_layer':'1.996',
         'adopted':1.896,'basis':'PDF33 scan clearly reads1.896; source scan is not altered.'},
        {'table':'IV(a)','location':'rpm and percent design-speed rows','text_layer':'column order scrambled by text extraction',
         'adopted':'17220.2,17119.1,17125.1,17196.8,17218.5,17224.5rpm in reading order4004,3978,3977,3974,3976,3975',
         'basis':'Read directly against PDF29 scan; no numerical source repair.'},
        {'table':'V(a-f)','location':'repeated rotor radii, including scan damage on V(a)',
         'adopted':'Common repeated radii transcribed from clearly legible V(b) PDF33; no interpolation.',
         'basis':'Tables specify the same design streamline coordinates at every reading.'}],
      'text_layer_corrections':[
        {'page':32,'location':'V(a), RP1 efficiency','old':'0.7Y9','new':'.799'},
        {'page':32,'location':'V(a), RP9 rotor exit angle','old':'38 1 9','new':'38.9 deg'},
        {'page':33,'location':'V(b), RP2 rotor inlet radius','old':'24.522','new':'24.572 cm'},
        {'page':33,'location':'V(b), RP5 rotor PR','old':'1.996','new':'1.896'},
        {'page':34,'location':'V(c), RP9 rotor PR','old':'t -965','new':'1.965'},
        {'page':35,'location':'V(d), RP1 inlet P0 and rotor PR','old':'9 97; 1 9 R P','new':'9.93 N/cm2; 1.980'},
        {'page':35,'location':'V(d), RP2 top row','old':'absent in extracted text',
         'new':'r_in24.572cm r_out23.932cm angle_out47.7deg T_in287.9K TR1.274 P_in10.13N/cm2 PR1.967'},
        {'page':35,'location':'V(d), RP9 top row','old':'absent in extracted text',
         'new':'r_in18.158cm r_out19.004cm angle_out46.0deg T_in288.1K TR1.241 P_in10.12N/cm2 PR1.987'},
        {'page':35,'location':'V(d), RP3 efficiency','old':'3.804','new':'.804'},
        {'page':36,'location':'V(e), RP4 inlet T0','old':'238.5','new':'288.5 K'},
        {'page':36,'location':'V(e), RP6 inlet P0','old':'19.16','new':'10.16 N/cm2'},
        {'page':36,'location':'V(e), RP7 rotor PR','old':'1.798','new':'1.998'},
        {'page':36,'location':'V(e), RP8 rotor PR','old':'2 . ~ 1 7','new':'2.017'},
        {'page':37,'location':'V(f), RP5 rotor PR','old':'1.022','new':'2.022'},
        {'page':37,'location':'V(f), RP9 rotor inlet radius','old':'10.158','new':'18.158 cm'},
        {'page':52,'location':'VI(b), RP7 inlet P0','old':'19.il','new':'19.11 N/cm2'},
        {'page':54,'location':'VI(d), RP6 inlet T0','old':'35Y.1','new':'359.1 K'},
        {'page':55,'location':'VI(e), RP2 inlet P0','old':'j0.57','new':'20.57 N/cm2'},
        {'page':55,'location':'VI(e), RP7 inlet P0 and stator PR','old':'23.30; e.949','new':'20.30 N/cm2; .949'},
        {'page':56,'location':'VI(f), RP7 outlet radius','old':'19.950','new':'19.990 cm'},
        {'page':56,'location':'VI(f), RP8 inlet P0','old':'20.20','new':'20.24 N/cm2'}],
      'text_layer_correction_basis':'All listed corrections are readings of the unaltered source scan, not changes '
        'to the NASA table. Ordinary OCR whitespace, letter-O for zero, minus/dot decimal substitutions and '
        'lost row labels are normalized by manual scan transcription. Damaged or omitted repeated radii '
        'are taken from the complete matching rows of V(b) and VI(b). No published numerical value is repaired '
        'using an efficiency target or smoothing.',
      'limitations':[
        'The highest-flow surveyed reading4004 (20.95kg/s) is used as the choke reference proxy. The report labels '
        'it maximum flow; it does not tabulate an independently demonstrated asymptotic choke plateau.',
        'The lowest-flow surveyed reading3976 (18.20kg/s) is near stall. The separate plotted stall boundary is '
        'not a measured tabular performance point and is not substituted for it.',
        'The source does not state instrument-limit coverage probabilities or reconstruction model uncertainties.',
        'Raw circumferential station3 data are not numerically tabulated; published radial blade-edge reductions '
        'are preserved and derived stage profiles are identified as derived.'
      ]}
    raw_doc={'source_pdf':'NASA-TP-1338.pdf','method':'Manual transcription against scan, aided by existing text layer; '
      'no interpolation, curve digitization, smoothing, or performance fitting.',
      'map_columns':['reading','mass_flow_kg_s','corrected_speed_rpm','percent_design_speed','rotor_pr','rotor_tr','rotor_eta',
                     'stator_pr','stator_tr','stage_pr','stage_tr','stage_eta'],
      'map_table_IV_a':MAP,'profile_columns':['rotor_pr','rotor_tr','rotor_eta','rotor_exit_absolute_angle_deg',
        'rotor_inlet_total_temperature_k','rotor_inlet_total_pressure_N_cm2','stator_pr','stator_tr',
        'stator_exit_absolute_angle_deg','stator_inlet_total_temperature_k','stator_inlet_total_pressure_N_cm2'],
      'profiles_tables_V_VI':PROFILES,'source_span_percent_from_tip':SPAN_FROM_TIP,
      'rotor_radius_in_cm':R_ROTOR_IN,'rotor_radius_out_cm':R_ROTOR_OUT,
      'stator_radius_in_cm':R_STATOR_IN,'stator_radius_out_cm':R_STATOR_OUT,
      'repairs':doc['transcription_repairs'],'text_layer_corrections':doc['text_layer_corrections'],
      'text_layer_correction_basis':doc['text_layer_correction_basis']}
    (raw/'stage35-performance-transcription.json').write_text(json.dumps(raw_doc,indent=2)+'\n')
    (truth/'performance.yaml').write_text(yaml.safe_dump(doc,sort_keys=False,width=110))
    checks={'map_points':len(points),'map_rows_expected':6,'radial_rows_per_reading':9,'radial_rows_total':54,
            'overall_efficiency_max_abs_error':max(map_errors),'rotor_profile_efficiency_max_abs_error':max(profile_errors),
            'efficiency_tolerance_abs':.005,'overall_efficiency_acceptance':max(map_errors)<=.005,
            'rotor_profile_efficiency_acceptance':max(profile_errors)<=.005,
            'source_scan_values_repaired':False,'text_layer_misreadings_corrected':True}
    (truth/'performance-checks.json').write_text(json.dumps(checks,indent=2)+'\n')
    print(json.dumps(checks,indent=2))
    return 0 if checks['overall_efficiency_acceptance'] and checks['rotor_profile_efficiency_acceptance'] else 1

if __name__=='__main__': sys.exit(main())
