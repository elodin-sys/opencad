"""Replay closed allocation receipts and join Stage 35 physical outcomes to their charges."""
from contextlib import contextmanager
from functools import wraps
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import runpy
import subprocess
import sys
import tempfile
import tomllib
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
STATION_CHECK = ROOT / "opengrid/bench/reproductions/stage35_mature_interface/check.py"
historical_station_view = runpy.run_path(str(STATION_CHECK.parents[1] / "stage35_historical_expense.py"))["historical_station_view"]
_STATION_POLICY = runpy.run_path(str(STATION_CHECK))
STATION_LIMITS = _STATION_POLICY["RELATIVE_LIMITS"]
MOMENTUM_LIMITS = _STATION_POLICY["MOMENTUM_LIMITS"]
TAKEOVER = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
BOOK = TAKEOVER / "campaign-ledger-refresh/per-machine"
FIVE = TAKEOVER / "combined-budget-public-restarts-20261128/stage35-five-public-conservation/readback.json"
FINE = TAKEOVER / "failure-reproductions-20261129/stage35/followon-terminal/fine-terminal.json"
RECONCILER_SHA = "831ce2e90e91504103356890b866a9f7185692453c258bfea258eeecf074bbcb"
FIVE_SHA = "36de72ff67da2e4cec7eeb3e4e9595d8b5e6b4a3d0040d5bd83b1687ec7b5b2f"
FINE_SHA = "11e45742f2f41626a31f37e095e2aee80137c949e7977c7ae4ad3a855f2a5152"
RESTART_OWNER = (TAKEOVER / "failure-reproductions-20261129/rotor37/public-speedline"
                 / "phase-continuation/block/physical-successor")
RESTART_RELEASE = "931d4d7daf6731accfe6fa0010548a53d96d70ff91c97a3ff806018ff2362c01"
SPATIAL_OWNER = RESTART_OWNER.parents[2] / "terminal-residual-location/public-one"
SPATIAL_RELEASE = "77ab16f386829003b288d0cf27678f8f6366bd60e9d3b16d8a0bff0a1707451f"
HOLD_OWNER = RESTART_OWNER.parents[2] / "full-pressure-hold"
HOLD_RELEASE = "0b55549bd95f3a490e484aaa9c1e93bb0c03b37a557419e0ee2f86939084487d"
HOLD_GRANT = "524fc7250abd4969a29380948089848d90596d14b63dcf2348387dfa1e1f62b8"
HOLD_PUBLIC = "b0ccbbe602695d7ee3cb088326c1393f22184917f1ff6e293727c516c43577f7"
HOLD_RUN = "r37peak-1398f5f1c7274ce4"
CONTACT_OWNER = (SPATIAL_OWNER.parent / "passage-feature/stationary-shock/max-row/signed-budget/accepted-step"
                 / "reconstruction-action/public-contact-corrector/public-neighbor-budget/fresh-second-sweep"
                 / "native-quiet-observer/public-patch/masked-five-gas/independent-equal-work/stationary-hub"
                 / "global-actuator-preflight/sparse-restart/native-pair")
CONTACT_RELEASE = "f35eaae2150cf13fbab290a0a5eeb961c05ce1bbfb4c1017a66886e44d1d20e7"
CONTACT_GRANT = "804d038771d5d8795c166cfac1c1b0c866e39965b9fc21ebfbdfb500c718caa4"
CONTACT_RUN = "r37peak-76ea28df44a24f95"
SHARED_OWNER = CONTACT_OWNER / "native-patch-trajectory/dynamic-contact/shared-native-trajectory"
SHARED_RELEASE = "095de90e0834940039a17d4f18f64ae8f96d04ac6335609dcc4602b1f3401030"
SHARED_GRANT = "1bbb42f056c73034b4a8b6373d1fe58d5fe420886d80ae0210bea6ffd082f1a4"
SHARED_RUN = "r37peak-49697ea19bc74a43"
SHARED_SETTLEMENT = "c86081dab2667c663dd9a7d48d55195a32dffaddbef23cc86db599e1807c8d27"
STAGE_MATURE_OWNER = (TAKEOVER / "failure-reproductions-20261129/stage35/tip-local-flux/mature-limiter-audit"
                      / "peak-prevention/mature-cloud/owner/successor")
STAGE_MATURE_RELEASE = "b9f44169c94acda09d5bc2eb095af368bb1ec5bb73d26683aba0b9db65ee4068"
STAGE_MATURE_GRANT = "7429c2dbcd66000e980a0d52791de89fc5bc0cb607923c8679bcb47f9c592be8"
STAGE_MATURE_ROW = "bbeb401db9804f629de719720a858cb0cebd0200de735774dd576ccaf2811f61"
STAGE_MATURE_RUN = "s35short-1deffe61c3884fa9"
STAGE_MATURE_SETTLEMENT = "5273683413df7bac1e1c1bf6eb297aef5ee9d7f338f36450ce8267c35d5a41dd"
STAGE_PLATFORM_OWNER = STAGE_MATURE_OWNER.with_name("platform-json")
STAGE_PLATFORM_RELEASE = "434bc5ff3c7a1dcf6fb1702924ad15c457e0d41374dc910ad8b23fc90e7e2be8"
STAGE_PLATFORM_ROW = "a64716241ba0c9b1d2659b174c2abe700f0ee0c11f209819d88b8c0ea5a309a3"
STAGE_PLATFORM_SETTLEMENT = "45431270b4d2957f627e3b31c364934a85c865ea619ce25e18916eb45baf03a1"
STAGE_RUNTIME_OWNER = STAGE_MATURE_OWNER.with_name("native-refusal")
STAGE_RUNTIME_RELEASE = "aa8cd8b4f509bc10ef8cbfce005bbe75b647ae6858c808dc9921292a0e7c4d3d"
STAGE_RUNTIME_ROW = "ed70e0993e63a8514084dcd3d8a90988d74a78b07d637d4401c6b460f7ed505a"
STAGE_RUNTIME_SETTLEMENT = "6f2cbdf5774c0037f0bf7231f94ea75e66e83162a0c9d727855b2e8dd2673d12"
STAGE_FINE_OWNER = (TAKEOVER / "failure-reproductions-20261129/stage35/followon-terminal"
                    / "fine-tip-crosscheck/fine-limiter-recovery/owner")
STAGE_FINE_RELEASE = "a08db73578cb6d4f84c88baae66b3885a275fa97a5f89cc9dbfbbe61230e852b"
STAGE_FINE_ROW = "1729d46666541a011f8853880f548d7b5d25752ee80b3199f20a81b34a1bc7ba"
STAGE_CAPTURE_OWNER = STAGE_FINE_OWNER.parent / "candidate-failure-capture-v2/owner"
STAGE_CAPTURE_RELEASE = "9701f6a6a52fc37a4efdd0d3a75088d7a3b8a08da7e1116ae6db3d4680fbe23f"
STAGE_CAPTURE_ROW = "d9f1f59da5cce7be42aec85a842047feec1c908ba4f08409d9bd22e5bccf6100"
STAGE_FINE_SETTLEMENT = "a0ae3be4a0248dd6e738cd20e4ce9092c0bd04d144929a35d06e47812326bf7d"
STAGE_FINE_REVIEW = "b6de737166910b9bcbee15f94968ad3c3da67dc9648a3ab4d6a673851cda4156"
STAGE_FIXED_OWNER = STAGE_FINE_OWNER.parent / "fixed-cfl10/owner"
STAGE_FIXED_RELEASE = "50d994cd4b80d8a191b7bda1f84e876987ac94c419a6d929c707257771149fcc"
STAGE_FIXED_ROW = "4dbd51db918ee30b209886a88cb9a522a8ccd2c4a695c687c9709ee177e4deae"
STAGE_CAPTURE_SETTLEMENT = "e2b6c6579f0bb5dc257bbfbf92c49732e904504ea0d9cd396928b53f6f9e2d02"
STAGE_CAPTURE_REVIEW = "b6aef93fc500df5d70b7a09e0c44a501a91d5957cbf93330506829f000fb7d3b"
STAGE_RHS_OWNER = STAGE_FINE_OWNER.parent / "rhs-location/owner"
STAGE_RHS_RELEASE = "4bd6551c2bac380f1e24d13ddbbc2e10337200082e6ba0aecdd291a1caf55148"
STAGE_RHS_ROW = "6392086ac46145b52ad63244580ce584dc5ca130e1c818271d969169f588e770"
STAGE_FIXED_SETTLEMENT = "e5bdb3bc334e0206d263947e21b2a3cdc546681e646dec02e497183b958cca73"
STAGE_FIXED_REVIEW = "993cb0539902fdaba2156ddaca54d394ad4b12052fd6d21593dc472d401edf7e"
STAGE_TARGET_TIME_OWNER = STAGE_RHS_OWNER.parent / "target-time-recovery/owner"
STAGE_TARGET_TIME_RELEASE = "a476b227d7d93a64656371578f2e312acd921641332e6e41ba9327ef36534985"
STAGE_TARGET_TIME_ROW = "cc9aad7d7e093deb8d97ae8321b9bddcf91c34e29fab70166319e326c642cb8b"
STAGE_RHS_SETTLEMENT = "d9b1795177520e80d5199277dbb7778a22b25b093bbc85035d6491e01d87e3df"
STAGE_RHS_REVIEW = "b03cbedb4ba81ca40467b19b18cb3e2b71a610255fe29dab507edc855cdf7da3"
STAGE_RHS_CONTROL = "f849e3d15b4102ef603cf456ceaf672320c6bb6acc7ef1b2e027d2de7a28832a"
STAGE_SST_OWNER = STAGE_TARGET_TIME_OWNER.parent / "sst-term-replay/owner"
STAGE_SST_ROW = "b7102335ec3a2c72cb9d06ee7324f67decdd97668964eac347b0595bd497b2ff"
STAGE_SST_RELEASE = "47a986119909c0045aef5f3f7a1416371b60bd3cbe7a5d4171009ed93b344b85"
STAGE_SST_KIT = "74b9f314adc26d633b50ed9cdc0d01b291c8b161f8ea23e819f25cbf7dddea5f"
STAGE_TARGET_TIME_SETTLEMENT = "c96856e7f500b1c5cbedd8be9c7a713dea049646851c31669012773338d59768"
STAGE_TARGET_TIME_REVIEW = "7354139ad3af2112fffe3c3aaeb4e97ae544b96c40f3e00d2dc46dc57dd5e77c"
STAGE_SST_SETTLEMENT = "1c565f766b83195937e3b8e4738af0ef5b9867a75ce25da334ef285aaa0ddf87"
STAGE_SST_REVIEW = "cb30ec53464303081ee6b86275d4c2dc4d47e755a633de304f3c22fe4e426bdb"
STAGE_SST_RETURN_OWNER = STAGE_SST_OWNER.parent / "outer-return-recovery/owner"
STAGE_SST_RETURN_RELEASE = "8f75b48cfa5bb1f0294dc036c64b94a65fc3451326ec6717b61976e101dc45f2"
STAGE_SST_RETURN_ROW = "2723ede6df4650ff2a3cfaa5f4b896daf1429afa928e2b01223e8493611fd0b3"
STAGE_SST_RETURN_SCIENCE = "f6f8988d7c78617e5893e7f7306041a4ae93eed0cde11da6b7a8c3dd2a83b40a"
STAGE_SST_RETURN_ZERO = "18e0979a47bf6ccd57d4e4593c24bf2f071a5cf8c0e899c86cc795565b118eb6"
STAGE_SST_RETURN_ZERO_REVIEW = "46b3297d44d21317be41bf504a865b05854e493e0ba598c09eb2e35730582283"
STAGE_SST_RETRY_OWNER = STAGE_SST_RETURN_OWNER.parent / "admission-retry"
STAGE_SST_RETRY_RELEASE = "7870d4aa0b652a746a8af72c62656047ca9c351f6c1acca8085beafe16b7c8a2"
STAGE_SST_RETRY_SETTLEMENT = "b71d2482cfe864b3ceb2afe66569e6cd90f1fdba899e23c1553fce47589e851a"
STAGE_SST_RETRY_REVIEW = "c19e7d276e0fd2947ff4dd7d426f60308d528813d83b93d6079f14d58b3f20fe"
STAGE_PRESSURE_OWNER = (TAKEOVER / "stage35-incremental-points/peak-surface-audit-20261130/pressure-search"
                        / "operating-point-authority/november-coarse-pair/physical/owner")
STAGE_PRESSURE_RELEASE = "e8b6eb3d8acdd8c30dcdd50f71628260a2da3aaa66c31b0e61a438e583585268"
STAGE_PRESSURE_ROW = "23f91bcf6e5766e284d01ca3f0bea643c23945a5f37e1ac262ed3abc2901dec7"
STAGE_PRESSURE_SCIENCE = "b68f2fd13ed83d53b553103ec6deb76794f27077eb0b8a1a203a652318ed7f5e"
STAGE_PRESSURE_SCOPE = "stage35-coarse-peak-paired-outlet-pressure-401"
STAGE_PRESSURE_SETTLEMENT = "545ceeed40e51c092240f643860da0b6c98e950bbca128a854e853a89a55a9a5"
STAGE_PRESSURE_REVIEW = "fd6182181997bed4e798057ef25c6399add00ded05cf1505f46a11ea57f442f3"
STAGE_FIFTH_GAS_ROW = "c250179c029cc6b81efd24aec8b3fb2db4ee7d10a3c152d693562ca26bd15f84"
STAGE_FIFTH_GAS_ELF = "6ade614225687bba6a4b8c21715ce2bb0f68aa96cb232f89ac711370abed1943"
STAGE_FIFTH_GAS_REFERENCE = "542fd78ae48e611d637f2cd4c7e82bf4b828fce340dee5bcb9f1c7edbcbd9430"
STAGE_FIFTH_GAS_OWNER = STAGE_SST_RETURN_OWNER.parent / "gas-implicit-row/fine-five/owner"
STAGE_FIFTH_GAS_SCOPE = "stage35-fine-fifth-gas-implicit-row"
STAGE_FIFTH_GAS_RELEASE = "07040c2357a37ad422e5fa2071283a3cff4e61250b4c9ef26e9440948d1ee4a0"
STAGE_FIFTH_GAS_SETTLEMENT = "e3f26b0324d957d88d3b017b01c2d11eaec5745f8bfc300054fdfaea266595b5"
STAGE_FIFTH_GAS_REVIEW = "d84be166940b33e6a1062e0c2d36a8e7774d0874501560f893bc508361426480"
STAGE_GAS_STREAM_OWNER = STAGE_FIFTH_GAS_OWNER.parent / "separate-stream/owner"
STAGE_GAS_STREAM_SCOPE = "stage35-fine-fifth-gas-row-separate-stream"
STAGE_GAS_STREAM_ROW = "bc458b399a81fbbabf12fc72797a6d9824145b2ebc428c8309d8925194f64685"
STAGE_GAS_STREAM_RELEASE = "9ee9c447c9d4e48619b61fc4c7d534237c6d917a33ed54d7e43794329b25e3ad"
STAGE_GAS_STREAM_REVIEW = "e1d807e19442949a10d5081da5c5cebb98aaf43c82efc97107fe7cdc975ee0e6"
STAGE_GAS_STREAM_SETTLEMENT = "d67e2f591163adc715d26b4080b995380fee31f9b0ee4f3eb584184837177e54"
STAGE_WARM21_OWNER = STAGE_FINE_OWNER.parents[1] / "fresh-start-onset/steady-restart-phase/physical-issue/owner"
STAGE_WARM21_RELEASE = "eef600464c53ff150b634d3954ee387bf86ac41ebfbcbce88787471426c8aa02"
STAGE_WARM21_SCOPE = "stage35-fine-choke-u201-warm21"
STAGE_WARM21_ROW = "c7ef4e0e410e828c757d0cbd4a6a8773023e464c8b5fbf52fd4a5109bb8a0848"
STAGE_WARM21_REVIEW = "47eb42ac3413543b26635a76ce2e217062808b25893c1cd67bc4bb7c0e5b52a8"
STAGE_WARM21_SETTLEMENT = "473dc6d587119adec4e0f85c8bb32bdccac31a16b00b1e81fb6236204170654f"
STAGE_WARM21_ASSESSMENT = "5b1d1756e974dfb63dfd1a9e7720a4768ef3131e13f27e5e504da158bc5de774"
STAGE_HALF_CAP_OWNER = STAGE_WARM21_OWNER.parent / "half-update-cap/owner"
STAGE_HALF_CAP_SCOPE = "stage35-fine-choke-u201-half-gas-update"
STAGE_HALF_CAP_RELEASE = "f3a7790fcb3134a885627de6f86f0b98375668b75c5054758621483f9e531877"
STAGE_HALF_CAP_ROW = "e3668cbd837cff6c6ae907c84cb509d77ba634ce57be6ed2a2c0ed40552c5d7f"
STAGE_HALF_CAP_RUN = "s35short-7d01b1b314234397"
STAGE_HALF_CAP_GRANT = "5e0fb4ef49344d592b18b853ca842e5694f5b4d2e46bb09aa45bf36e2dee6032"
STAGE_HALF_CAP_REVIEW = "65efd80a29a1ebcc5345509b4e20eaf871e3c1f73b3fb3e3646a98112d7155da"
STAGE_HALF_CAP_SETTLEMENT = "936252e231362f8482536304efcf3d569df47afd7c10aa97a1fe8ad9556f995b"
STAGE_HALF_CAP_ASSESSMENT = "198499c74e70989349cf4d5410085a2b44cebada3ab851d743929642cdf4a475"
STAGE_U202_OWNER = TAKEOVER / "stage35-incremental-points/peak-surface-audit-20261130/fine-u202-native-row-254/pay/owner"
STAGE_U202_RELEASE = "2ffd842fdba49f332a4dca77b6b68c51cf13b81157242ca2a52ca1f5f1b64360"
STAGE_U202_ROW = "50a00d8cf37717312613ded12f7c437ea2389e60c617d6c5fbb41a7a92db3d23"
STAGE_U202_RUN = "s35short-69723a8c3b654a03"
STAGE_U202_GRANT = "f2662db6346ddc078befec537c7050b72db452340f8c0d96dae25ddf8233d192"
STAGE_U202_REVIEW = "a27832d5228db698d6c4980a626c69644932ba9f4db0d64bb489ed5316c06545"
STAGE_U202_SETTLEMENT = "adb8a575ccf5978af43d3c28e267525bf16bba454c1a517ea6ea1179d36635f7"
STAGE_U202_ASSESSMENT = "c74d418e59eb8f62cb29a48cef7f9b52cc28fde0c26edb8ab27d9442b45b1092"
STAGE_U202_BOX_OWNER = STAGE_U202_OWNER.parents[2] / "fine-u202-native-row-successor-255/pay/owner"
STAGE_U202_BOX_RELEASE = "a44c460a7feb1924f78880c456de3458593dacd9eb276c44c4f436f5a95be52e"
STAGE_U202_BOX_ROW = "00e6fa49bd03b0f2c769af35254a5c85b7f2e42e1dabf36b72a2e45fa715ae9b"
STAGE_U202_BOX_GRANT = "ab3de056996de2e526c3be834a44b85fa7021272cbb8f57b4246d9a2efc9d703"
STAGE_U202_BOX_RUN = "s35short-cddf0370045c486d"
STAGE_U202_BOX_REVIEW = "c1abe6939fc76d8f02b43dcf326308755c55021b46df0538bb98ddfbae0d556d"
STAGE_U202_BOX_SETTLEMENT = "ce0a82b2795cca04fe1d1baab8d08cdfd598f9a36a64234a19aaf406c42b6729"
STAGE_U202_BOX_ASSESSMENT = "fcad493a4369d9c299ce55b1d198d1c3f451d40ca0918a208c042eed7c64d98a"
ROTOR_COMMON_OWNER = RESTART_OWNER.parents[2] / "fine-shared-pressure-u303"
ROTOR_COMMON_RELEASE = "083b0b35e04b41d7a0402f4e3eca177694357a3a03c5fc12c20203e58a1bc5f2"
ROTOR_COMMON_ROW = "cea2fa9129f5410d0c8765f2cab89fc2f33d84109a643a54965ee3d45bbe838f"
ROTOR_COMMON_ISSUE = "351b7a63-a5a5-53ed-bd9b-92544bdda4fe"
ROTOR_COMMON_RUN = "r37peak-b401421c52e94dd3"
ROTOR_COMMON_GRANT = "14e6be200ee36a9d7b999345188a6c9cfae096d42d5f2ed44df8f633f05b3a86"
ROTOR_COMMON_REVIEW = "109382f0dc991bc61685e6177aea65e91728c874ca369fd65ad88a1133b35cdf"
ROTOR_COMMON_SETTLEMENT = "23279f63eaa374ece78d108dead88c840c7b76cfb6dcddce500ad90111ff1aee"
ROTOR_COMMON_ASSESSMENT = "60b7cd0f110e8e5b5d59832467437694207cde99b3073b445fec606de189cfe8"
ROTOR_PROTECTED_OWNER = ROTOR_COMMON_OWNER.with_name("fine-shared-pressure-u303-protected-166")
ROTOR_PROTECTED_RELEASE = "5800029d9a750250915a3c0416a69f9af9a5f28a4a5f14ddf83a53a9b837269a"
ROTOR_PROTECTED_ROW = "dba3db40f975b04375d950df4babea7d9df3e4a8aacbbf3ff52df6b52006ee2b"
ROTOR_PROTECTED_ISSUE = "1052ac0c-4047-5771-ae73-b0c66e113413"
ROTOR_PROTECTED_RUN = "r37peak-d1d499a586d24754"
ROTOR_PROTECTED_GRANT = "a4c5c36e479a8261558af8ca34d53705fd882bc0334509b13a62d1facf926919"
ROTOR_PROTECTED_REVIEW = "37527b8d2bd26e71d77487be5eeeb4328cbccb109fafc1e486b5d975379491cd"
ROTOR_PROTECTED_SETTLEMENT = "689541add8a4904e12f3fb9229b002fd76cfacdba4e958f67c563e0ccd0e513f"
ROTOR_PROTECTED_ASSESSMENT = "2232b13ffa8b4d62d5b9e985c3127da4b81bd8bf2ad32510a014eec1521f9f10"
ROTOR_RANK_FILE_OWNER = ROTOR_COMMON_OWNER.with_name("fine-shared-pressure-u303-rank-files-168")
ROTOR_RANK_FILE_RELEASE = "375a200fafc08de7cbb1c9854f6ec4b53f784c4579f412ed3ea264f59b8593de"
ROTOR_RANK_FILE_RUN = "r37peak-8e76a7d96fe5403f"
ROTOR_RANK_FILE_GRANT = "d9e6a43a7a7cc2e5f776dc7a82bcf95cbdf999a0286e2acfea881dec71aeb96c"
ROTOR_PRESSURE_OWNERS = (ROTOR_COMMON_OWNER, ROTOR_PROTECTED_OWNER, ROTOR_RANK_FILE_OWNER)
ROTOR_PRESSURE_ACCOUNTS = {"rotor_common_pressure", "rotor_protected_pressure", "rotor_rank_file_pressure"}
FINE_CAPTURE_ACCOUNTS = {"stage_fine_limiter", "stage_candidate_capture", "stage_fixed_cfl", "stage_rhs_location",
                         "stage_target_time_recovery", "stage_sst_term_replay", "stage_sst_return_recovery", "stage_sst_admission_retry"}
RESERVATION_ACCOUNTS = FINE_CAPTURE_ACCOUNTS | ROTOR_PRESSURE_ACCOUNTS | {"stage_peak_pressure_pair", "stage_fifth_gas_row", "stage_gas_stream",
                                               "stage_warm21", "stage_half_cap", "stage_u202_row", "stage_u202_box"}
STAGE_FINE_TIPS = (8898380, 8898784, 8899188)
SHARED_ROLES = ("rebuild1", "carry1", "fresh1")
METRICS = ("interface_mass", "interface_total_enthalpy")
COLUMN = "Stage 35 rotor-to-stator mismatch, mass / energy / axial momentum / tangential momentum (%)"
SLOTS = {
    ("stage-35", "1"): "1/choke",
    ("stage-35", "0.8"): "0.8/choke",
    ("stage-35", "0.64"): "0.64/choke",
    ("stage-35 (D133)", "1 / peak only"): "1/peak",
    ("stage-35 (D133)", "0.8 / peak allocation"): "0.8/peak",
    ("stage-35 (D133)", "0.64 / peak allocation"): "0.64/peak",
}
LEGACY = (
    "Six of nine Stage 35 operating cases are accepted. "
    "The five previously accepted cases exceed the 0.1% rotor-to-stator mass and energy-flow limits. "
    "Keeping those cases rules out an all-pass assembly for this edition. "
    "The fine peak returned an independently accepted ordinary operating result."
)
D133 = (
    "Six of nine Stage 35 operating cases returned verified native solver files. "
    "All three chokes and all three peaks exceeded the 0.1% limits for both mass and energy flow "
    "between the rotor and stator. All three near-stall cases and the full campaign wall time remain open."
)
D135 = (
    "Six of nine Stage 35 operating cases returned verified native solver files. "
    "All three chokes and all three peaks exceeded the 0.10% mass limit and the 0.11% energy limit "
    "between the rotor and stator. All three near-stall cases and the full campaign wall time remain open."
)
D136 = (
    "Six of nine Stage 35 operating cases returned verified native solver files. "
    f"All three chokes and all three peaks meet the {STATION_LIMITS['mass']:.2%} mass limit "
    f"and the {STATION_LIMITS['energy']:.2%} energy limit between the rotor and stator. "
    "Four of these six miss the separate tangential momentum limit. All three near-stall cases "
    "and the full campaign wall time remain open."
)

CURRENT = D136.replace(
    "Four of these six miss the separate tangential momentum limit.",
    f"All six also meet the {MOMENTUM_LIMITS['axial']:.2%} axial and {MOMENTUM_LIMITS['tangential']:.2%} tangential momentum limits.",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reconciler():
    source = BOOK / "reconcile.py"
    require(hashlib.sha256(source.read_bytes()).hexdigest() == RECONCILER_SHA,
            "unrecognized allocation reconciler")
    spec = importlib.util.spec_from_file_location("allocation_reconciler", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # This private reader launches just one child, the original Stage 35 native receiver.
    # Give that child the frozen sources that issued these receipts.

    def verify_handback(command):
        require(command[:3] == [sys.executable, "-IB", str(module.ordinary.a.HAND)],
                "unexpected receipt verifier")
        wrapper = Path(__file__).resolve().parent / "reproductions/stage35_ordinary_handback.py"
        return subprocess.check_output([*command[:2], str(wrapper), *command[3:]])

    module.ordinary.subprocess = SimpleNamespace(check_output=verify_handback,
                                                 CalledProcessError=subprocess.CalledProcessError)
    return module


def include_diagnostic(r, directory, pin, rows, phase, completed_note, *, describe=None, machine="rotor-37",
                       level="0.64", mesh_cells="6761892", mesh_note="original fine mesh", owner_source="owner.py"):
    options = dict(describe=describe, machine=machine, level=level, mesh_cells=mesh_cells,
                   mesh_note=mesh_note, owner_source=owner_source)
    if (directory, pin) not in ((STAGE_FINE_OWNER, STAGE_FINE_RELEASE), (STAGE_CAPTURE_OWNER, STAGE_CAPTURE_RELEASE),
                                (STAGE_FIXED_OWNER, STAGE_FIXED_RELEASE), (STAGE_RHS_OWNER, STAGE_RHS_RELEASE),
                                (STAGE_TARGET_TIME_OWNER, STAGE_TARGET_TIME_RELEASE), (STAGE_SST_OWNER, STAGE_SST_RELEASE),
                                (STAGE_SST_RETURN_OWNER, STAGE_SST_RETURN_RELEASE), (STAGE_SST_RETRY_OWNER, STAGE_SST_RETRY_RELEASE)):
        return _include_diagnostic(r, directory, pin, rows, phase, completed_note, **options)
    with historical_station_view(ROOT, STAGE_FINE_OWNER.parent):
        book, booking, run, grant = _include_diagnostic(r, directory, pin, rows, phase, completed_note, **options)
        # The capture reader restores sys.modules after opening an owner. Keep its verified
        # modules for deferred account and expense reads through the returned public API.
        modules = tuple(sys.modules[k] for k in ("fine_contract", "fixed_contract") if k in sys.modules)
    def scoped(fn):
        @wraps(fn)
        def read(*args, **kwargs):
            with historical_station_view(ROOT, STAGE_FINE_OWNER.parent, modules):
                if directory in (STAGE_TARGET_TIME_OWNER, STAGE_SST_OWNER, STAGE_SST_RETURN_OWNER, STAGE_SST_RETRY_OWNER):
                    # This owner imports its sibling predecessor lazily during account reads.
                    with capture_reader_imports(directory):
                        return fn(*args, **kwargs)
                return fn(*args, **kwargs)
        return read
    book.account = scoped(book.account)
    r.paid_rec = scoped(r.paid_rec)
    return book, booking, run, grant


def _include_diagnostic(r, directory, pin, rows, phase, completed_note, *, describe, machine, level,
                        mesh_cells, mesh_note, owner_source):
    """Add a frozen diagnostic's account and keep its charge separate from validation."""
    release = r.doc(directory / "release.json", pin)
    if directory in (STAGE_SST_OWNER, STAGE_SST_RETURN_OWNER):
        history = r.module("history", directory / "history.py", release["files"]["history.py"])
        owner, _ = history.signed_owner(directory, pin)
        if directory == STAGE_SST_OWNER:
            recovery = r.module("stage195_closure_readback", directory.parent / "closure-readback/recovery.py",
                                "4a9f2ed3921a035fbb1763c46ff268d975968fbf9356b872c5324f03346eb229")
            recovery.install(owner)
    else:
        if directory in (STAGE_SST_RETRY_OWNER, STAGE_PRESSURE_OWNER, STAGE_FIFTH_GAS_OWNER,
                         STAGE_GAS_STREAM_OWNER, STAGE_WARM21_OWNER, STAGE_HALF_CAP_OWNER, STAGE_U202_OWNER, STAGE_U202_BOX_OWNER, *ROTOR_PRESSURE_OWNERS):
            # Match the issuing entry point before allowing sibling imports.
            for member, digest in release["files"].items():
                path = directory / member
                require(path.resolve() == path and directory in path.parents and r.sha(path) == digest,
                        "different signed diagnostic owner source")
        owner = r.module("ledger_diagnostic_" + pin[:12], directory / owner_source, release["files"][owner_source])
    owner.verify(pin)
    book = owner.f.n
    contract = (owner.p if directory in ROTOR_PRESSURE_OWNERS else
                owner if hasattr(owner, "ISSUE") else owner.s)
    booking, run, grant = book.admitted(book.BOOK / (contract.ISSUE + ".issued.json"))
    require(grant["scope"] == contract.SCOPE and grant["machine"] == machine
            and grant["level"] == level and grant["native_rows"] == rows and grant["release_sha256"] == pin,
            "unexpected diagnostic experiment")
    historical_row = r.paid_rec

    def paid_row(row, pins, fine_proof):
        if row["occurrence_id"] != run.name:
            return historical_row(row, pins, fine_proof)
        close = run / "financial-close/settled.json"
        closed = r.doc(close, pins[run.name])
        paid = book.positive(run, grant, booking, book.BOOK / (grant["reservation_id"] + ".settled.json"))
        require(paid == row and closed["run_id"] == run.name and closed["charge"] == row["charge_ref"],
                "restart settlement disagrees with the independent account")
        charge = r.readref(row["charge_ref"])
        outcome = r.readref(closed["disposition"])
        if describe is not None:
            note = describe(r, owner, run, closed, outcome, pins[run.name])
        elif outcome["error"]:
            note = "Stopped during the one-update diagnostic. The disposition records the first blocker."
        else:
            note = completed_note
        seconds, dollars = row["charged_seconds"], charge["actual_usd"]
        cells = [machine, phase, mesh_cells, "reused", "reused", mesh_note, note,
                 "—", "—", f"{seconds:.3f}".rstrip("0").rstrip("."), f"{dollars:.2f}"]
        return {**row, "estimated_compute_usd": dollars, "slot": grant["scope"],
                "closed_utc": closed["closed_utc"], "settlement": r.ref(close),
                "disposition": closed["disposition"], "ledger_cells": cells, "accepted_slot": None}

    r.finance = SimpleNamespace(**(vars(r.finance) | {"n": book}))
    r.paid_rec = paid_row
    return book, booking, run, grant


def include_restart(reconciler):
    include_diagnostic(reconciler, RESTART_OWNER, RESTART_RELEASE, {"baseline1": 1, "changed1": 1},
                       "0.64 / one-update restart comparison",
                       "One constant-pressure and one changing-pressure restart update. Diagnostic only.")


def hold_screen_note(screen, gates):
    """Describe only the finite window the authenticated native arms actually returned."""
    first = gates["changed501"]
    require(set(gates) == ({"changed501", "fixed501"} if first["admit_fixed"] else {"changed501"}),
            "held-window control roster disagrees with the first arm")
    require(all(g["passed"] is True and g["physical_health"] is True and g["role"] == role and
                g["formal_score"] is None and 302 <= g["native_rows"] <= 501 for role, g in gates.items()),
            "unaccepted or foreign native pressure gate")
    bad = first["held"]["first_definite_failure"]
    if not first["admit_fixed"]:
        expected = "first_held_window_failed" if bad else "unresolved_or_surface_gate"
        require(screen == expected, "pressure-window outcome disagrees with the native history")
        if bad:
            return (f"The first fully commanded flow window failed at update {bad['update']} "
                    f"(upper bound {bad['upper_kg_s']} kg/s against 20.52). "
                    f"The changed-pressure arm returned {first['native_rows']} updates. "
                    "Settled flow remains open.")
        return "The changed-pressure arm ended without qualifying the fixed-pressure comparison. Settled flow remains open."
    require(all(g["native_rows"] == 501 for g in gates.values()) and first["held"]["strictly_above"]
            and gates["fixed501"]["held"]["strictly_below"] and screen in
            ("finite_window_with_matched_response", "finite_window_response_unresolved"),
            "unqualified paired 501-update result")
    finding = ("The flow and pressure responses cleared the paired thresholds."
               if screen == "finite_window_with_matched_response" else "The paired response remains unresolved.")
    return f"Both pressure arms returned 501 updates. {finding} Settled flow remains open."


def include_pressure_hold(r, assessment_pin, evidence):
    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == owner.SCOPE
                and disposition["official_score"] is None, "foreign held-pressure disposition")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"),
                        disposition=closed["disposition"], formal_score=None)
        if disposition["error"] is not None or closed["owner_error"] is not None:
            require(not assessment_pin, "scientific claim after failed owner or return")
            evidence["status"] = "paid_without_scientific_result"
            return "The allocation closed with an owner or return failure. No pressure-window result was accepted."
        if not assessment_pin:
            evidence["status"] = "paid_awaiting_assessment"
            return "The allocation closed. Independent review of the returned pressure history is pending."
        path = run / "scientific-result.json"
        result = r.doc(path, assessment_pin)
        returned = disposition["return"]
        require(result["settlement_sha256"] == settlement_pin and result["settled"] is False
                and result["new_mesh_evidence"] is False and result["formal_score"] is None
                and result["native_bytes"] == returned["native_bytes"]
                and set(result["arms"]) == set(returned["arms"]), "assessment belongs to a different close")
        gates = {}
        release = r.doc(HOLD_OWNER / "release.json", HOLD_RELEASE)
        window = r.module("ledger_hold_window", HOLD_OWNER / "window.py", release["files"]["window.py"])
        for role, rec in returned["arms"].items():
            require(role in ("changed501", "fixed501"), "foreign pressure-hold phase")
            event = r.doc(run / (role + "-issue.json"), rec["issue_sha256"])
            manifest = r.doc(run / role / "manifest.json", rec["manifest_sha256"])
            gate = r.doc(run / (role + "-gate.json"), rec["gate_sha256"])
            require(event == manifest["issue"] and event["run_id"] == run.name and event["phase"] == role
                    and event["reservation_sha256"] == HOLD_GRANT and event["release_sha256"] == HOLD_RELEASE
                    and gate["manifest_sha256"] == rec["manifest_sha256"] and gate == result["arms"][role],
                    "held-pressure native event, manifest or gate differs")
            history = r.safe(run / role / "history.csv", manifest["files"]["history.csv"]["sha256"])
            head, rows = window.read_table(history)
            require(window.inspect_window(head, rows) == gate["held"]
                    and len(rows) == gate["native_rows"], "native pressure window differs from its gate")
            gates[role] = gate
        expected = owner.s.compare_pair(run)
        require(expected == {k: v for k, v in result.items() if k not in
                             ("arms", "settlement_sha256", "native_bytes")}, "mismatched paired pressure comparison")
        note = hold_screen_note(result["screen"], gates)
        evidence.update(status=result["screen"], assessment=r.ref(path),
                        native_rows={role: g["native_rows"] for role, g in gates.items()})
        return note

    context = include_diagnostic(r, HOLD_OWNER, HOLD_RELEASE, {"changed501": 501, "fixed501": 501},
                                 "0.64 / first full-pressure window", None, describe=describe)
    _, booking, run, grant = context
    require(run == HOLD_OWNER / HOLD_RUN and booking["coarse_authority_sha256"] == HOLD_GRANT
            and booking["coordinator_public_sha256"] == HOLD_PUBLIC and grant["registration_attempt"] == 90
            and grant["formal"] is False, "unexpected held-pressure owner or grant")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"))
    return context


def include_contact_pair(r, assessment_pin, evidence):
    roles = {"ordinary1": 1, "contact1": 1}

    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == owner.SCOPE
                and disposition["official_score"] is None, "foreign contact-pair disposition")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"),
                        disposition=closed["disposition"], formal_score=None)
        if disposition["error"] is not None or closed["owner_error"] is not None:
            require(not assessment_pin, "scientific claim after failed owner or return")
            evidence["status"] = "paid_without_scientific_result"
            return "The allocation closed with an owner or return failure. The paired measurement remains open."
        if not assessment_pin:
            evidence["status"] = "paid_awaiting_assessment"
            return "The allocation closed. Independent review of the paired measurements is pending."

        path = run / "scientific-result.json"
        result = r.doc(path, assessment_pin)
        returned = disposition["return"]
        require(result["settlement_sha256"] == settlement_pin and result["formal_score"] is None
                and result["native_bytes"] == returned["native_bytes"]
                and set(result["arms"]) == set(returned["arms"]) == set(roles),
                "contact assessment belongs to a different close or pair")
        for role, rec in returned["arms"].items():
            event = r.doc(run / (role + "-issue.json"), rec["issue_sha256"])
            manifest = r.doc(run / role / "manifest.json", rec["manifest_sha256"])
            gate = r.doc(run / (role + "-gate.json"), rec["gate_sha256"])
            require(event == manifest["issue"] and event["run_id"] == run.name and event["phase"] == role
                    and event["rows"] == 1 and event["reservation_sha256"] == CONTACT_GRANT
                    and event["release_sha256"] == CONTACT_RELEASE and gate["manifest_sha256"] == rec["manifest_sha256"]
                    and gate == result["arms"][role] == owner.s.gate(run / role, role, event, 120)
                    and gate["passed"] is True, "contact native event, manifest or gate differs")
        comparison = owner.s.compare_pair(run)
        require(comparison == {k: v for k, v in result.items() if k not in ("arms", "settlement_sha256", "native_bytes")}
                and comparison["outcome"] in ("true_global_one_update_density_improved", "true_global_candidate_refused")
                and comparison["terminal_public_window_measured"] is False
                and comparison["operating_point_137000_measured"] is False, "unverified whole-grid comparison")
        evidence.update(status=comparison["outcome"], assessment=r.ref(path), native_rows=roles,
                        relative_squared_density_change=comparison["relative_squared_density_change"])
        return (f"The equal-work one-update comparison changed the whole-grid squared density residual by "
                f"{100 * comparison['relative_squared_density_change']:+.6g}%. "
                "The terminal convergence window and the separate 137000 Pa operating point remain open.")

    context = include_diagnostic(r, CONTACT_OWNER, CONTACT_RELEASE, roles,
                                 "0.64 / whole-grid contact comparison", None, describe=describe)
    _, issue, run, grant = context
    require(run == CONTACT_OWNER / CONTACT_RUN and issue["coarse_authority_sha256"] == CONTACT_GRANT
            and issue["coordinator_public_sha256"] == HOLD_PUBLIC and grant["registration_attempt"] == 124
            and grant["formal"] is False, "unexpected whole-grid contact owner or grant")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"))
    return context


def include_shared_state(r, assessment_pin, evidence):
    rows = dict.fromkeys(SHARED_ROLES, 1)

    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == owner.SCOPE
                and disposition["official_score"] is None, "foreign shared-state disposition")
        own = r.doc(run / "owner/owner.json", closed["verified_owner"]["sha256"])
        require(own["run_id"] == run.name and own["registration_sha256"] == SHARED_GRANT
                and own["release_sha256"] == SHARED_RELEASE, "different shared-state native owner")
        issued = [role for role in SHARED_ROLES if role + "_issued_utc" in own]
        ended = [role for role in SHARED_ROLES if role + "_ended_utc" in own]
        require(issued == list(SHARED_ROLES[:len(issued)]) and ended == issued[:len(ended)]
                and len(issued) - len(ended) <= 1, "nonsequential shared-state role record")
        require(all(own[role + "_issued_utc"] <= own[role + "_ended_utc"] for role in ended)
                and all(own[first + "_ended_utc"] <= own[second + "_issued_utc"] for first, second in zip(issued, issued[1:])),
                "overlapping or reversed shared-state native clocks")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"), disposition=closed["disposition"],
                        issued_roles=issued, native_processes_ended=ended, formal_score=None)
        if disposition["error"] is not None or closed["owner_error"] is not None or closed["overrun_s"]:
            require(not assessment_pin, "scientific claim after failed shared-state owner or return")
            evidence["status"] = "paid_without_scientific_result"
            return (f"The allocation stopped with {len(ended)} of three native commands recorded as finished. "
                    "Review the first failed startup, handback or physical check before repeating the comparison.")
        returned = disposition["return"]
        require(closed["held_vm_h"] == 0 and ended == list(SHARED_ROLES) and set(returned["arms"]) == set(rows),
                "missing shared-state native role")
        if not assessment_pin:
            evidence["status"] = "paid_awaiting_assessment"
            return "Three native commands returned. Their settled physical comparison awaits independent review."

        path = run / "scientific-result.json"
        result = r.doc(path, assessment_pin)
        require(result["settlement_sha256"] == settlement_pin and result["formal_score"] is None
                and result["native_bytes"] == returned["native_bytes"] and result["arms"].keys() == rows.keys(),
                "shared-state assessment belongs to a different close or roster")
        for role in SHARED_ROLES:
            rec = returned["arms"][role]
            event = r.doc(run / (role + "-issue.json"), rec["issue_sha256"])
            manifest = r.doc(run / role / "manifest.json", rec["manifest_sha256"])
            gate = r.doc(run / (role + "-gate.json"), rec["gate_sha256"])
            require(event == manifest["issue"] == owner.s.issue(role, grant, own, SHARED_GRANT, own[role + "_issued_utc"])
                    and event["run_id"] == run.name and event["phase"] == role and event["rows"] == 1
                    and gate["manifest_sha256"] == rec["manifest_sha256"] and gate["role"] == role
                    and gate == result["arms"][role] == owner.s.gate(run / role, role, event, 120)
                    and gate["passed"] is True, "shared-state native event, manifest or physical gate differs")
        # Source uses integer keys for original updates 51 and 52. The sealed JSON records them as strings.
        comparison = json.loads(json.dumps(owner.s.compare_pair(run), allow_nan=False))
        require(comparison == {k: v for k, v in result.items() if k not in ("arms", "settlement_sha256", "native_bytes")}
                and comparison["outcome"] in ("fresh_current_state_reduces_second_sample", "fresh_current_state_second_sample_refused")
                and comparison["terminal_public_window_measured"] is False and comparison["operating_point_137000_measured"] is False,
                "unverified shared-state comparison")
        change = comparison["second_relative_squared_density_change"]
        evidence.update(status=comparison["outcome"], assessment=r.ref(path), native_rows=rows,
                        second_relative_squared_density_change=change,
                        one_sample_residual_over_allowance=comparison["one_sample_residual_over_allowance"],
                        quiet_branch_equal=comparison["quiet_branch_equal"])
        if comparison["outcome"] == "fresh_current_state_second_sample_refused":
            decision = "The second correction failed the residual or quiet-point check. Stop this correction here."
        else:
            decision = "The second correction passed at this sample. A settling window is still needed."
        return (f"After reproducing the first corrected state, the fresh correction changed the next squared "
                f"density residual by {100 * change:+.6g}% versus carrying the same state. {decision} "
                "The 137000 Pa operating point and rig efficiency remain open.")

    context = include_diagnostic(r, SHARED_OWNER, SHARED_RELEASE, rows,
                                 "0.64 / shared-state second correction", None, describe=describe)
    _, booking, run, grant = context
    require(run == SHARED_OWNER / SHARED_RUN and booking["coarse_authority_sha256"] == SHARED_GRANT
            and booking["coordinator_public_sha256"] == HOLD_PUBLIC and grant["registration_attempt"] == 127
            and grant["formal"] is False, "unexpected shared-state owner or grant")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"))
    return context


def include_stage_mature_limiter(r, assessment_pin, evidence):
    return stage_limiter_account(r, assessment_pin, evidence, STAGE_MATURE_OWNER, STAGE_MATURE_RELEASE,
                                 STAGE_MATURE_ROW, 182, SHARED_SETTLEMENT, "1 / mature peak limiter diagnostic")


def include_stage_platform_retry(r, assessment_pin, evidence):
    return stage_limiter_account(r, assessment_pin, evidence, STAGE_PLATFORM_OWNER, STAGE_PLATFORM_RELEASE,
                                 STAGE_PLATFORM_ROW, 184, STAGE_MATURE_SETTLEMENT, "1 / mature peak limiter retry")


def include_stage_runtime_repair(r, assessment_pin, evidence):
    return stage_limiter_account(r, assessment_pin, evidence, STAGE_RUNTIME_OWNER, STAGE_RUNTIME_RELEASE,
                                 STAGE_RUNTIME_ROW, 185, STAGE_PLATFORM_SETTLEMENT, "1 / mature peak MPI runtime repair")


def include_stage_fine_limiter(r, assessment_pin, evidence):
    return stage_limiter_account(r, assessment_pin, evidence, STAGE_FINE_OWNER, STAGE_FINE_RELEASE,
                                 STAGE_FINE_ROW, 187, STAGE_RUNTIME_SETTLEMENT, "0.64 / mature peak limiter diagnostic")


def fine_arm_observations(arm):
    zones = arm["zones"]
    require([z["points"] for z in zones] == [9397683, 7645869] and arm["all_cores"] == 368
            and len(arm["station"]) == arm["initial_update_pressure"]["native_rows"] == 8
            and set(arm["probes"]) == {str(g) for g in STAGE_FINE_TIPS}, "incomplete fine limiter observations")
    counts = [z["cold_count"] for z in zones]
    minima = [z["minimum"]["K"] for z in zones]
    require(all(type(n) is int and 0 <= n <= z["points"] and z["invalid_rows"] == 0 and math.isfinite(t)
                and t > 0 and (t < 100) == bool(n) for n, t, z in zip(counts, minima, zones, strict=True))
            and arm["all_zones_recovered"] is (not any(counts)), "invalid fine whole-zone census")
    tips = {str(g): zones[0]["spots"][str(g)]["K"] for g in STAGE_FINE_TIPS}
    for gid, endpoint in tips.items():
        values = arm["probes"][gid]["temperature_K"]
        require(len(values) == 8 and math.isfinite(endpoint) and endpoint > 0 and abs(values[-1] - endpoint) < 1e-5,
                "inconsistent fine tip history")
    require(arm["remaining"] == [g for g in STAGE_FINE_TIPS if tips[str(g)] < 100], "fine original tip cohort differs")
    final = arm["station"][-1]
    mass, energy = (final[k]["relative_gap"] for k in ("mass", "enthalpy"))
    balance = arm["field_integrals"]["whole_stage_signed_pct"]
    require(all(math.isfinite(v) and v >= 0 for v in (mass, energy)) and math.isfinite(balance),
            "invalid fine native station measurement")
    controls = {"interface_mass_pct": 100 * mass, "interface_energy_pct": 100 * energy,
                      "interface_mass_pass": mass <= STATION_LIMITS["mass"],
                      "interface_energy_pass": energy <= STATION_LIMITS["energy"],
                      "whole_stage_signed_pct": balance,
                      "pressure_outside_rows": [entry["outer"] for entry in arm["initial_update_pressure"]["out_of_band"]]}
    return counts, minima, tips, controls


def fine_limiter_outcome(result, returned, verified, evidence):
    """Retain the two complete zone counts and the temperatures of the registered three-site cohort."""
    data = result["data"]
    roles = tuple(returned["roles"])
    disposition = result["disposition"]
    expected_status = {"matched-candidate-returned": "two_registered_arms",
                       "candidate-untested-time-budget": "stock_returned_candidate_withheld_for_time",
                       "candidate-untested-no-original-tip-cold-at-stock-end": "original_did_not_reproduce_candidate_withheld"}
    require(disposition in expected_status and disposition == returned["end_disposition"]
            and expected_status[disposition] == verified["status"]
            and result["continuous_original_update_12501_assessed"] is False
            and result["terminal_design_assessed"] is False, "foreign fine restart disposition")
    paired = roles == ("stock", "candidate")
    require(paired == (disposition == "matched-candidate-returned"), "wrong fine limiter arm roster")
    temperatures = {}
    controls = {}
    for role in roles:
        arm = data[role]
        counts, minima, temperatures[role], controls[role] = fine_arm_observations(arm)
        evidence[role + "_cold_counts"] = counts
        evidence[role + "_zone_minima_K"] = minima
    remaining = data["stock"]["remaining"]
    require(bool(remaining) == (disposition != "candidate-untested-no-original-tip-cold-at-stock-end"),
            "fine branch disagrees with remaining cold tips")
    evidence.update(status=verified["status"], disposition_outcome=disposition, native_rows=dict.fromkeys(roles, 8),
                    persisting_original_rotor_ids=remaining, original_tip_endpoint_K=temperatures, native_controls=controls)
    if not paired:
        if remaining:
            return "Stock returned eight updates with original cold tips remaining. The time budget withheld the limiter arm."
        return "All three original rotor tips recovered on stock after eight updates. The conditional limiter arm was untested."
    counts = evidence["candidate_cold_counts"]
    evidence["full_thermal_recovery"] = not any(counts)
    evidence["per_original_tip_change_K"] = {g: temperatures["candidate"][g] - t for g, t in temperatures["stock"].items()}
    return (f"Stock and limiter each returned eight updates. The fine-grid limiter left {counts[0]} rotor and "
            f"{counts[1]} stator points below 100 K. The steady operating case remains open.")


def fine_aborted_stock(r, owner, run, grant, credentials, settlement_pin, error, evidence):
    """An aborted container may have a separately sealed stock receipt, without a paired science result."""
    pins = re.findall(r"partial-stock-status=([0-9a-f]{64})(?![0-9a-f])", str(error))
    if not pins:
        return None
    require(len(pins) == 1, "ambiguous fine abort-stock receipt")
    assessed = owner.assess(credentials, grant, None, settlement_pin)
    rec = assessed["partial_stock"]
    require(assessed["status"] == "charged_without_scientific_claim" and assessed["formal_score"] is None
            and assessed["settlement"] == evidence["settlement"] and assessed["partial_stock_receipt_sha256"] == pins[0]
            and rec == r.doc(run / "partial-stock-status.json", pins[0]), "foreign fine abort-stock assessment")
    evidence["partial_stock_receipt"] = r.ref(run / "partial-stock-status.json")
    evidence["stock_preservation"] = rec["status"]
    if rec["status"] in ("no_completed_stock_receipt", "partial_stock_reception_or_verification_failed"):
        return None
    require(rec["status"] == "verified_stock_evidence_from_aborted_occurrence" and rec["native_rows"] == 8
            and rec["paired_result"] is False and rec["formal_score"] is None
            and set(rec["original_tip_K"]) == {str(g) for g in STAGE_FINE_TIPS}
            and len(rec["zone_minimum_K"]) == 2
            and all(math.isfinite(t) and t > 0 for t in [*rec["original_tip_K"].values(), *rec["zone_minimum_K"]])
            and rec["remaining_original_ids"] == [g for g in STAGE_FINE_TIPS if rec["original_tip_K"][str(g)] < 100],
            "incomplete fine original-arm recovery on abort")
    evidence.update(status="paid_aborted_with_verified_stock", native_rows={"stock": 8},
                    original_tip_endpoint_K={"stock": rec["original_tip_K"]}, stock_zone_minima_K=rec["zone_minimum_K"],
                    persisting_original_rotor_ids=rec["remaining_original_ids"])
    return "The paid fine-grid diagnostic stopped. A separate receipt recovered eight verified stock updates. The limiter comparison remains open."


def fixed_step_summary(diagnostic):
    """Summarize the independently checked per-zone readings, including a partial return."""
    step = diagnostic["fixed_cfl10"]
    count = step["observed_complete_master_and_zone_updates"]
    endpoint = diagnostic["status"] == "completed_candidate_only"
    if step.get("outcome") == "no attributable histories":
        require(type(count) is int and count == 0 and not endpoint and "readings" not in diagnostic
                and "live_prefix" not in diagnostic and step["native_endpoint_available"] is False
                and step["fifth_update_completed"] is False and step["effective_fixed10_through_last_complete_update"] is False
                and step["formal_score"] is None, "zero-history return claimed native progress")
        return {"observed_complete_updates": 0, "passed_prior_abort_update": False,
                "measured_fixed_cfl10": False, "full_endpoint_available": False}
    require(type(count) is int and 0 <= count <= 8 and step["historical_189_rows"] == 4
            and step["fifth_update_completed"] is (count >= 5) and step["native_endpoint_available"] is endpoint
            and (not endpoint or count == 8) and step["same_boot_stock"] is False and step["formal_score"] is None,
            "inconsistent fixed-CFL update count or native endpoint")
    valid = step["effective_fixed10_through_last_complete_update"]
    require(type(valid) is bool and (count > 0 or not valid), "a fixed step requires native measurements")
    return {"observed_complete_updates": count, "passed_prior_abort_update": count >= 5,
            "measured_fixed_cfl10": valid, "full_endpoint_available": endpoint}


def capture_outcome(verified, evidence):
    """The sealed candidate-only owner separates original child evidence from an eight-update endpoint."""
    require(verified["settlement"] == evidence["settlement"] and verified["formal_score"] is None,
            "capture assessment belongs to another settlement")
    if "candidate_diagnostic" not in verified:
        require(verified["status"] == "charged_without_scientific_claim" and "full_geometry" not in verified,
                "missing verified candidate evidence")
        evidence["status"] = "paid_without_scientific_result"
        return "The candidate-only allocation closed without verified solver evidence. Review its technical disposition."
    diagnostic = verified["candidate_diagnostic"]
    index = verified["capture"]
    require(verified["same_boot_stock"] is False and index["same_boot_stock"] is False and
            index["capture_verified"] is True and index["formal_score"] is None and
            index["status"] == diagnostic["status"], "foreign candidate-only capture")
    evidence.update(status=diagnostic["status"], capture_sha256=verified["capture_sha256"],
                    guest_exit=index["native_exit"], native_bytes=index["wire_bytes"])
    if verified["status"] == "completed_candidate_only":
        require(evidence["status"] == "completed_candidate_only" and index["native_exit"] == 0,
                "complete candidate without successful native return")
        arm = verified["full_geometry"]
        counts, minima, tips, controls = fine_arm_observations(arm)
        evidence.update(native_rows={"candidate": 8}, candidate_cold_counts=counts, candidate_zone_minima_K=minima,
                        original_tip_endpoint_K={"candidate": tips}, native_controls={"candidate": controls},
                        full_thermal_recovery=not any(counts))
        return (f"Eight candidate updates returned. {counts[0]} rotor and {counts[1]} stator points were below 100 K. "
                "The stock reference came from a separate allocation.")
    require(verified["status"] == "charged_without_scientific_claim" and "full_geometry" not in verified
            and evidence["status"] != "completed_candidate_only", "incomplete capture claimed as a completed endpoint")
    if "child" in diagnostic:
        child = diagnostic["child"]
        evidence.update(child_exit=child["rc"], printed_rows={name: len(value["rows"])
                        for name, value in diagnostic["readings"].items()}, advancing_ranks=diagnostic["rank_advance_count"])
        if evidence["status"] == "native_nonzero_with_diagnostic":
            return (f"The native candidate exited {child['rc']} after {evidence['printed_rows']['run.csv']} "
                    "complete master rows. Review the captured native log before repeating it.")
        return "The native monitor or subsequent reduction stopped. The verified diagnostic retains the child output."
    if "live_prefix" in diagnostic:
        evidence["printed_rows"] = {n: len(v["rows"]) for n, v in diagnostic["live_prefix"]["rows"].items()}
        return "The guest was interrupted. Only the verified live prefix survives; an eight-update endpoint is unavailable."
    return "The candidate-only guest stopped before it returned verified child measurements."


@contextmanager
def capture_reader_imports(directory=None):
    # Both immutable fine-grid editions use bare imports such as "job" and "prepare".
    # Select the signed reader in its own import scope, then restore historical callers.
    names = ("job", "capture", "handback", "live", "prepare", "compact", "pressure", "station", "native_geometry",
             "capture_contract", "capture_v2_transport", "capture_v2_per_machine_core", "inherit", "fixed_contract",
             "fixed_cfl10_native_transport", "fixed_cfl10_per_machine_core", "rhs", "scope", "prebulk", "rhs_contract",
             "rhs_location_transport", "rhs_location_finance", "owner", "capture_transport", "predecessor",
             "rhs_time_recovery_transport", "rhs_time_recovery_finance", "history", "preparation", "carrier",
             "sst_finance_target_verifier", "sst_term_replay_transport", "sst_term_replay_finance", "target_return",
             "sst_return_recovery_transport", "sst_return_recovery_finance", "closed",
             "observed", "hold_gate", "measurements", "receiver", "descriptor", "prior_replay",
             "refusal_contract", "refusal_finance", "refusal_transport", "transfer_check",
             "custody", "five_transport", "assessment", "physics", "target_gate", "gas_stream", "readback",
             "scope254", "wire254", "scope255", "wire255", "box_receipt", "bundle", "native", "row_read")
    if directory in ROTOR_PRESSURE_OWNERS:
        names += ("plan", "record", "finance", "engineering", "stations", "independent", "platform_check", "wire",
                  "synchronized_control", "guest_capture")
    previous = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    path = sys.path.copy()
    try:
        if directory is not None:
            sys.path.insert(0, str(directory))
        yield
    finally:
        sys.path[:] = path
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(previous)


def include_stage_candidate_capture(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_CAPTURE_OWNER,
                                release=STAGE_CAPTURE_RELEASE, registration=STAGE_CAPTURE_ROW, attempt=189,
                                previous_settlement=STAGE_FINE_SETTLEMENT, phase="0.64 / fine peak candidate-only diagnostic",
                                owner_source="capture_owner.py")


def include_stage_fixed_cfl(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_FIXED_OWNER,
                                release=STAGE_FIXED_RELEASE, registration=STAGE_FIXED_ROW, attempt=191,
                                previous_settlement=STAGE_CAPTURE_SETTLEMENT, phase="0.64 / fine peak fixed CFL 10",
                                owner_source="owner.py")


def include_stage_rhs_location(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_RHS_OWNER,
                                release=STAGE_RHS_RELEASE, registration=STAGE_RHS_ROW, attempt=193,
                                previous_settlement=STAGE_FIXED_SETTLEMENT, phase="0.64 / fine peak residual location",
                                owner_source="owner.py")


def include_stage_target_time_recovery(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_TARGET_TIME_OWNER,
                                release=STAGE_TARGET_TIME_RELEASE, registration=STAGE_TARGET_TIME_ROW, attempt=194,
                                previous_settlement=STAGE_RHS_SETTLEMENT, phase="0.64 / fine peak residual location, target time recovery",
                                owner_source="owner.py")


def include_stage_sst_term_replay(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_SST_OWNER,
                                release=STAGE_SST_RELEASE, registration=STAGE_SST_ROW, attempt=195,
                                previous_settlement=STAGE_TARGET_TIME_SETTLEMENT,
                                phase="0.64 / fine peak SST turbulence terms", owner_source="owner.py")


def include_stage_sst_return_recovery(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_SST_RETURN_OWNER,
                                release=STAGE_SST_RETURN_RELEASE, registration=STAGE_SST_RETURN_ROW, attempt=196,
                                previous_settlement=STAGE_SST_SETTLEMENT,
                                phase="0.64 / fine peak SST control return", owner_source="owner.py")


def include_stage_sst_admission_retry(r, assessment_pin, evidence):
    return fine_capture_account(r, assessment_pin, evidence, directory=STAGE_SST_RETRY_OWNER,
                                release=STAGE_SST_RETRY_RELEASE, registration=STAGE_SST_RETURN_ROW, attempt=196,
                                previous_settlement=STAGE_SST_RETURN_ZERO,
                                phase="0.64 / fine peak SST second admission", owner_source="owner.py")


def subsequent_stage_diagnostic(r, assessment_pin, evidence, *, directory, release, grant_fields,
                                phase, cells, mesh, summarize, read_existing=None, machine="stage-35", level="public-short"):
    """Attach one independent reservation and its separately authenticated scientific assessment."""
    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == grant["scope"]
                and disposition["official_score"] is None and closed["held_vm_h"] == 0,
                "foreign diagnostic disposition")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"),
                        disposition=closed["disposition"], formal_score=None)
        if not assessment_pin:
            if disposition["error"] and not disposition["return"]:
                evidence.update(status="charged_without_native_comparison", owner_error=disposition["error"])
                return "The allocation closed after a technical failure. No verified native comparison returned."
            evidence["status"] = "paid_awaiting_assessment"
            return "The allocation closed. Its scientific assessment is pending."
        path = run / "scientific-result.json"
        receipt = r.doc(path, assessment_pin)
        authority = SimpleNamespace(grant_sha256=booking["coarse_authority_sha256"],
                                    public_key_sha256=HOLD_PUBLIC, release_sha256=release)
        with capture_reader_imports(directory):
            if read_existing is None:
                verified = owner.assess(authority, grant, None, settlement_pin)
            else:
                verified = read_existing(owner, authority, grant, settlement_pin, path, assessment_pin)
        require(receipt == json.loads(json.dumps(verified, allow_nan=False))
                and receipt["formal_score"] is None and receipt["settlement"] == evidence["settlement"],
                "different independently replayed diagnostic")
        evidence["assessment"] = r.ref(path)
        return summarize(receipt, disposition, evidence)

    with capture_reader_imports(directory):
        context = include_diagnostic(r, directory, release, grant_fields["native_rows"], phase, None,
                                     describe=describe, machine=machine, level=level,
                                     mesh_cells=cells, mesh_note=mesh)
    _, booking, run, grant = context
    require(run == directory / grant["run_id"] and booking["coordinator_public_sha256"] == HOLD_PUBLIC
            and r.ref(run / "grant.json")["sha256"] == booking["coarse_authority_sha256"]
            and grant["formal"] is False and all(grant.get(k) == v for k, v in grant_fields.items()),
            "different diagnostic reservation, case or predecessor")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"),
                    registration_entry_sha256=grant["registration_entry_sha256"])
    return context


def pressure_pair_summary(result, disposition, evidence):
    status, native = result["status"], result["native"]
    evidence.update(status=status, formal_score=None)
    if status == "charged_without_native_comparison":
        require(native is None, "a technical closure cannot credit a native result")
        evidence["owner_error"] = result.get("owner_error")
        return "The allocation closed without a verified native comparison."
    roles, returned = result["roles"], disposition["return"]
    require(returned and not disposition["error"] and native["status"] == status and native["formal_score"] is None
            and returned["roles"] == roles and returned["native_exit"] == result["native_exit"]
            and returned["native_bytes"] == result["native_return_bytes"]
            and roles in ([], ["hold"], ["rise"], ["hold", "rise"]),
            "different native status, roles or received bytes")
    evidence.update(native_exit=result["native_exit"], native_return_bytes=result["native_return_bytes"], roles=roles)
    if status == "no_completed_stock":
        require("hold" not in roles and native["paired"] is False, "incomplete stock credited as a completed arm")
        evidence["verified_roles"] = []
        return "The native run ended before a verified 401-update baseline returned."
    require(status in ("completed_stock_only", "paired_pressure_diagnostic") and "hold" in roles,
            "unexpected pressure-comparison roles")
    evidence["stock"] = {k: native[k] for k in ("stock_gate", "whole_annulus_kg_s", "stock_tips",
                                               "stock_receipt_sha256", "stock_ordinary_target_flow")}
    if status == "completed_stock_only":
        require(native["paired"] is False and "comparison" not in native, "stock-only return claims a pair")
        evidence["verified_roles"] = ["hold"]
        return "The 100 kPa baseline returned 401 updates. There is no verified two-pressure result."
    pair = native["comparison"]
    require(native["paired"] is True and roles == ["hold", "rise"] and result["native_exit"] == 0
            and native["stock_gate"]["stock_pressure_admits_rise"] and pair["production_qualified"] is False
            and pair["outer_indices"] == [[301, 350], [351, 400]]
            and set(pair["means"]) == set(pair["terminal_flow_within_ordinary_band"]) == {"hold", "rise"}
            and pair["status"] == ("measured_short_load_response" if pair["short_load_response_resolved"]
                                    else "short_signal_inconclusive"), "inconsistent paired pressure result")
    evidence["verified_roles"] = ["hold", "rise"]
    evidence["pressure_response"] = {k: pair[k] for k in (
        "status", "outer_indices", "means", "paired", "pressure_command_resolved", "short_load_response_resolved",
        "controller_band_by_window", "stations", "terminal_flow_within_ordinary_band")}
    if pair["short_load_response_resolved"]:
        return "The matched 401-update runs resolved a short change in compressor work and pressure ratio."
    return "Both 401-update arms returned. The short windows did not resolve a material change in load."


def include_stage_peak_pressure_pair(r, assessment_pin, evidence):
    return subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_PRESSURE_OWNER,
        release=STAGE_PRESSURE_RELEASE, phase="1 / coarse peak outlet-pressure sensitivity",
        cells="4380059", mesh="original coarse mesh", summarize=pressure_pair_summary,
        grant_fields={"scope": STAGE_PRESSURE_SCOPE, "case": "coarse-U8000-two-pressure-short",
                      "registration_attempt": 204, "registration_entry_sha256": STAGE_PRESSURE_ROW,
                      "science_release_sha256": STAGE_PRESSURE_SCIENCE, "max_vm_seconds": 2200,
                      "native_rows": {"hold": 401, "rise_only_if_qualified": 401},
                      "post_ramp_outer_windows": [[301, 350], [351, 400]],
                      "predecessor_settlement_sha256": STAGE_SST_RETRY_SETTLEMENT,
                      "predecessor_review_sha256": STAGE_SST_RETRY_REVIEW})


def fifth_gas_summary(result, disposition, evidence, *, enrollment=None):
    """Summarize an authenticated local gas-row read, including the independent reference coverage."""
    status, native = result["status"], result["native"]
    evidence.update(status=status, formal_score=None, whole_zone_thermal_verdict=None, same_boot_stock=False)
    if "target_control_sha256" in result:
        returned = disposition["return"]
        require(returned and result["target_control_sha256"] == returned["target_sha256"]
                and result["native_exit"] == returned["native_exit"] and result["native_bytes"] == returned["native_bytes"],
                "different fifth-update target or child receipt")
        evidence.update(target_control_sha256=result["target_control_sha256"], native_exit=result["native_exit"],
                        native_bytes=result["native_bytes"])
    if status == "charged_without_native_comparison":
        require(native is None, "unassessed Stage charge claims gas rows")
        for k in ("owner_error", "reason", "target_control"):
            if k in result:
                evidence[k] = result[k]
        return "The allocation closed without a verified comparison of the two blade-wall gas rows."
    require(status in ("incomplete_observation", "incomplete_or_different_fifth_gas_rows", "matched_fifth_gas_rows")
            and native["status"] == status and native["formal_score"] is None and native["whole_zone_thermal_verdict"] is None
            and native["enrollment"] == (enrollment or STAGE_FIFTH_GAS_ROW) and native["diagnostic_elf_sha256"] == STAGE_FIFTH_GAS_ELF
            and native["source_196_science"] == STAGE_FIFTH_GAS_REFERENCE and "target_control_sha256" in evidence
            and native["native_exit"] == evidence["native_exit"], "different fifth gas update observation")
    evidence["reference_science_sha256"] = native["source_196_science"]
    for k in ("rank_identity", "reason", "incomplete_files", "native_rows_seen", "child_native_rc", "child_wall_s"):
        if k in native:
            evidence[k] = native[k]
    histories = {}
    for name, hist in native.get("history", {}).items():
        histories[name] = {"observed_rows": hist["observed_rows"], "compared_values": hist.get("compared_values", 0),
                           "match": hist["match"], "different_values": len(hist.get("different", []))}
        if hist.get("different"):
            histories[name]["first_difference"] = hist["different"][0]
    evidence["histories"] = histories
    qualified = native["qualified_local_row_comparison"]
    require(qualified is (status == "matched_fifth_gas_rows"), "contradictory local gas qualification")
    gas = native.get("gas_rows", {})
    evidence["gas_rows_status"] = gas.get("status", "unobserved")
    if gas.get("status") == "complete_accounting":
        require(set(gas["sites"]) == {"8898380", "6660469"} and gas["pressure_or_shaft_work_measured"] is False,
                "different gas diagnostic sites or pressure/work claim")
        evidence["gas_sites"] = {gid: {k: site[k] for k in ("physical_role", "row_owner", "wall_compatible_gas",
            "historical_post_U5_edge", "wall_grid_velocity_matches", "signed_available_energy")} for gid, site in gas["sites"].items()}
    if qualified:
        counts = {name: hist["compared_values"] for name, hist in histories.items()}
        require(evidence["native_exit"] == 0 and gas.get("matched") is True and "gas_sites" in evidence
                and all(site["historical_post_U5_edge"]["matched"] is True and site["wall_grid_velocity_matches"] is True
                        for site in evidence["gas_sites"].values())
                and native["five_histories_agree"] is True and all(h["match"] is True and h["observed_rows"] == 5
                for h in histories.values()) and counts == {"run.csv": 315, "history_0.csv": 125, "history_1.csv": 75}
                and native["rank_identity"] == {"advancing_ranks": 368, "physical_cores": 368, "rank_executables": 368,
                                                "live_rank0": True}, "incomplete native fifth-update comparison")
        return "Both fifth-update gas rows matched the prior states. All 515 native history values matched the earlier run."
    if gas.get("reason"):
        evidence["gas_rows_reason"] = gas["reason"]
    return "The native record does not establish a matched fifth-update comparison at both wall sites."


def include_stage_fifth_gas_row(r, assessment_pin, evidence):
    return subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_FIFTH_GAS_OWNER,
        release=STAGE_FIFTH_GAS_RELEASE, phase="0.64 / fine peak fifth gas update", cells="16764499", mesh="original fine mesh",
        summarize=fifth_gas_summary, grant_fields={
            "registration_attempt": 205, "registration_entry_sha256": STAGE_FIFTH_GAS_ROW,
            "scope": STAGE_FIFTH_GAS_SCOPE, "case": "fine-peak-fifth-implicit-gas-row",
            "diagnostic_binary_sha256": STAGE_FIFTH_GAS_ELF, "native_rows": {"candidate": 5},
            "science_release_sha256": "e447e2686a27df2d70e9d089bb3eec36ef7066ec5aa3655d39b6a8fa3866e4db",
            "prepared_input_sha256": "6a672ce5d2cea953689d6b72cb79100de60a0c1d91065447b1397461c88023f9",
            "target_control_sha256": "4404d2c2aca0bbde1795fc01a0b2ab7fb13770b663a9e28c74794fc6b4bf2766",
            "max_nodes": 1, "physical_clock_s_per_arm": 220, "target_max_seconds": 356, "max_vm_seconds": 1499,
            "max_native_bytes": 8388608, "max_compute_and_application_egress_usd": 8.25,
            "predecessor_owner_sha256": STAGE_PRESSURE_RELEASE, "predecessor_settlement_sha256": STAGE_PRESSURE_SETTLEMENT})


def gas_stream_summary(result, disposition, evidence):
    note = fifth_gas_summary(result, disposition, evidence, enrollment=STAGE_GAS_STREAM_ROW)
    native = result["native"]
    if "target_control_sha256" in evidence:
        evidence["verified_fresh_target_roles"] = ["reporter_healthy"]
    if native is None:
        return note
    streams = native.get("rank_stderr")
    if streams is not None:
        require(type(streams["bytes"]) is int and 0 < streams["bytes"] <= evidence["native_bytes"]
                and type(streams["files"]) is int and 0 <= streams["files"] <= 368
                and all(re.fullmatch(r"[0-9a-f]{64}", streams[name])
                        for name in ("sha256", "stdout_before_projection_sha256")),
                "unbound rank stderr evidence")
        evidence["rank_stderr"] = {key: streams[key] for key in
                                   ("bytes", "files", "sha256", "stdout_before_projection_sha256")}
    if native["qualified_local_row_comparison"]:
        require(streams is not None and streams["files"] == 368, "missing complete rank stderr for both gas rows")
    return note


def read_settled_gas_stream(owner, authority, grant, settlement_pin, path, assessment_pin):
    """Replay the signed owner's native review without writing its already-settled receipt."""
    source = path.read_bytes()
    require(hashlib.sha256(source).hexdigest() == assessment_pin, "different archived gas assessment")
    components = SimpleNamespace(core=owner.core, n=owner.n, s=owner.s, receiver=owner.receiver)
    native = owner.post.review(components, authority, grant, settlement_pin)

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate gas assessment key after JSON encoding")
        return obj

    archived = json.loads(source, object_pairs_hook=unique)
    # Native cell IDs can be integer keys. JSON also materializes native coordinate tuples as lists.
    replay = json.loads(json.dumps(native, allow_nan=False), object_pairs_hook=unique)
    require(json.dumps(replay, sort_keys=True, allow_nan=False) ==
            json.dumps(archived, sort_keys=True, allow_nan=False), "different replayed gas assessment")
    return archived


def warm21_summary(result, disposition, evidence):
    status, native = result["status"], result["native"]
    evidence.update(status=status, formal_score=None)
    if status == "charged_without_native_comparison":
        require(native is None, "technical closure cannot credit native temperatures")
        for key in ("owner_error", "prebulk_refusal", "reason", "native_exit", "native_bytes"):
            if key in result:
                evidence[key] = result[key]
        return "The allocation closed without a verified warm-restart measurement."
    ret = disposition["return"]
    require(ret and not disposition["error"] and native["classification"] == status
            and ret["native_exit"] == result["native_exit"] and ret["native_bytes"] == result["native_bytes"],
            "different native process or receipt size for the fine warm restart")
    evidence.update(native_exit=result["native_exit"], native_bytes=result["native_bytes"],
                    scientific_endpoint=native["scientific_endpoint"])
    if status == "technical_or_partial":
        require(native["scientific_endpoint"] is False, "interrupted child cannot credit a terminal census")
        evidence.update(guest_phase=native["guest_phase"], native_reason=native["native_reason"],
                        rows_at_exit=native["rows_at_exit"], partial_probe_histories=native["partial_probe_histories"],
                        retained=native["retained"])
        count = native["rows_at_exit"]
        if type(count) is int:
            return f"The warm restart stopped with {count} native rows. The terminal zone temperatures remain unverified."
        return "The warm-restart return is incomplete. Only the returned progress and probe histories are available."
    stations = native["stations"]["updates"]
    zones = native["terminal_whole_zones"]
    sites = native["wall_sites"]
    floor = native["terminal_whole_zones_at_or_above_100K"]
    require(status == "measured_observation" and native["scientific_endpoint"] is True and result["native_exit"] == 0
            and native["ranks"] == 368 and native["updates"] == 21
            and [s["update"] for s in stations] == list(range(202, 223))
            and set(sites) == {"AP1_T", "AP2_T", "AP3_T", "GUARD1_T", "GUARD2_T"}
            and all(len(s["history_K"]) == 21 for s in sites.values())
            and [z["points"] for z in zones] == [9397683, 7645869]
            and floor is all(z["invalid_rows"] == 0 and z["below_floor"] == 0 for z in zones),
            "inconsistent fine warm-restart endpoint or zone census")
    evidence.update(updates=21, ranks=368, first_probe_crossing=native["first_crossing"],
                    wall_sites=sites, terminal_whole_zones=zones, terminal_whole_zones_at_or_above_100K=floor,
                    final_station=stations[-1], station_max_deltas=native["stations"]["max_absolute_delta_by_native_column"])
    rotor, stator = (zone["minimum_K"] for zone in zones)
    note = f"After 21 updates, the rotor minimum was {rotor:.3f} K and the stator minimum was {stator:.3f} K."
    if native["first_crossing"] is not None:
        note += f" A monitored wall first fell below 100 K at update {native['first_crossing']}."
    return note


def half_cap_summary(result, disposition, evidence):
    note = warm21_summary(result, disposition, evidence)
    native = result["native"]
    if not evidence.get("scientific_endpoint"):
        require(not native or not ({"wall_oscillation", "bulk_comparison"} & set(native)),
                "interrupted warm restart cannot credit a paired endpoint")
        return note

    paired = native["wall_oscillation"]
    baseline, candidate = paired["baseline"], paired["candidate"]
    sites = set(native["wall_sites"])
    delta = paired["candidate_minus_baseline_K"]
    metrics = {"mean_absolute_odd_even_gap_K", "mean_odd_minus_even_K", "odd_U201_to_U221_K", "even_U202_to_U222_K"}
    require(set(delta) == set(baseline["sites"]) == set(candidate["sites"]) == sites,
            "different paired warm-restart probe sites")
    for site in sites:
        require(set(delta[site]) == metrics and
                all(math.isfinite(delta[site][key]) and
                    delta[site][key] == candidate["sites"][site][key] - baseline["sites"][site][key]
                    for key in metrics), "different unrounded paired wall-temperature change")
    zones = native["terminal_whole_zones"]
    physical = [{"zone": i, "points": z["points"], "below_100K": z["below_floor"],
                 "invalid": z["invalid_rows"], "minimum_K": z["minimum_K"]} for i, z in enumerate(zones)]
    require(physical == candidate["terminal_whole_zones"], "different paired terminal thermal census")
    evidence.update(wall_oscillation=paired, bulk_comparison=native["bulk_comparison"])
    return (f"At update 222 the rotor and stator minima were {zones[0]['minimum_K']} K and "
            f"{zones[1]['minimum_K']} K. The complete censuses counted {zones[0]['below_floor']} and "
            f"{zones[1]['below_floor']} points below 100 K. The temperature and station comparisons use "
            "the independently settled 21-update stock run.")


WARM21_LIMITS = {
    "physical_clock_s_per_arm": 240, "maximum_guest_seconds": 360, "maximum_upload_seconds": 390,
    "max_native_bytes": 2097152, "max_nodes": 1, "max_vm_seconds": 1349,
    "max_compute_and_application_egress_usd": 7.42,
}


def include_stage_warm21(r, assessment_pin, evidence):
    return subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_WARM21_OWNER,
        release=STAGE_WARM21_RELEASE, phase="0.64 / fine choke U201 to U222 warm restart",
        cells="16764499", mesh="original fine mesh", summarize=warm21_summary, grant_fields={
            "scope": STAGE_WARM21_SCOPE, "case": "fine-choke-u201-warm21", "registration_attempt": 229,
            "registration_entry_sha256": STAGE_WARM21_ROW,
            "science_release_sha256": "880191a4d63d7a8b4837dd2826767ec5b0a32410eeb6c3d784555ce8732199f1",
            "prepared_input_sha256": "3ef3e5e068a1451b0cb0e45b25131e1d78ce6b32a2aad4e0abdaed7c75db76c0",
            "descriptor_sha256": "31b0d04e5ac06d02d62abdb1754ed5f097511208e5930f158977dc9626544751",
            "native_rows": {"stock_warm21": 21}, "stage_upload_bytes": 4169297885, **WARM21_LIMITS,
            "predecessor_owner_sha256": STAGE_GAS_STREAM_RELEASE, "predecessor_review_sha256": STAGE_GAS_STREAM_REVIEW,
            "predecessor_settlement_sha256": STAGE_GAS_STREAM_SETTLEMENT})


def include_stage_half_cap(r, assessment_pin, evidence):
    context = subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_HALF_CAP_OWNER,
        release=STAGE_HALF_CAP_RELEASE, phase="0.64 / fine choke half gas-update cap",
        cells="16764499", mesh="original fine mesh", summarize=half_cap_summary, grant_fields={
            "scope": STAGE_HALF_CAP_SCOPE, "case": "fine-choke-u201-half-gas-update", "run_id": STAGE_HALF_CAP_RUN,
            "registration_attempt": 234, "registration_entry_sha256": STAGE_HALF_CAP_ROW,
            "science_release_sha256": "913e3bbbbd609d02e4c7307a0012f4d59d42461bebe55dc7105f3d38cfb3328b",
            "prepared_input_sha256": "0d8684c68ca9cd7fad698b4bfcc04972b7f0c17be59cbe330cbcb0a7bdc23dc5",
            "descriptor_sha256": "801b1b64b47fcddaf5280ead1abcae8bbb0cafd0198ca40b40ea810443a91ea6",
            "native_rows": {"half_cap_warm21": 21}, "stage_upload_bytes": 4169297967, **WARM21_LIMITS,
            "predecessor_owner_sha256": STAGE_WARM21_RELEASE, "predecessor_review_sha256": STAGE_WARM21_REVIEW,
            "predecessor_settlement_sha256": STAGE_WARM21_SETTLEMENT, "preceding_assessment_sha256": STAGE_WARM21_ASSESSMENT})
    require(context[1]["coarse_authority_sha256"] == STAGE_HALF_CAP_GRANT, "different signed half-cap grant")
    return context


def u202_row_summary(result, disposition, evidence):
    """Record one local gas update or its technical refusal, without scoring the machine."""
    status = result["status"]
    evidence.update(status=status, formal_score=None)
    if status == "charged_without_native_measurement":
        require(not ({"fine", "rank_count", "native_bytes"} & result.keys()),
                "a technical close cannot credit a gas row")
        for field in ("owner_error", "reason"):
            if field in result:
                evidence[field] = result[field]
        return "The fine-grid gas-row diagnostic closed without a verified native measurement."

    returned = disposition["return"]
    require(status == "measured_observation" and not disposition["error"] and returned
            and result["rank_count"] == 368 and returned["native_exit"] == 0
            and result["native_bytes"] == returned["native_bytes"] > 0,
            "missing or foreign native return for the U202 gas row")
    fine = result["fine"]
    require(fine["reference_fields_compared"] == 88 and set(fine["nodes"]) == {"8898380", "8898784", "6660469", "8899592"},
            "different U202 station fields or blade sites")
    temperatures = {site: row["native_gas_temperature_K"] for site, row in fine["nodes"].items()}
    require(all(math.isfinite(value) for value in temperatures.values()), "invalid U202 temperature")
    evidence.update(native_rows={"u202_observer": 1}, ranks=result["rank_count"], native_bytes=result["native_bytes"],
                    reference_fields_compared=88, sampled_blade_temperatures_K=temperatures)
    return "One fine-grid gas update returned on 368 cores. The four sampled blade temperatures and 88 reference fields were verified."


def include_stage_u202_row(r, assessment_pin, evidence):
    context = subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_U202_OWNER,
        release=STAGE_U202_RELEASE, phase="0.64 / fine choke U201 to U202 gas row",
        cells="16764499", mesh="original fine mesh", summarize=u202_row_summary, grant_fields={
            "scope": "stage35-fine-u201-one-native-gas-row", "case": "fine-choke-u201-to-u202-gas-row",
            "registration_attempt": 254, "registration_entry_sha256": STAGE_U202_ROW, "run_id": STAGE_U202_RUN,
            "native_rows": {"u202_observer": 1}, "max_nodes": 1, "max_vm_seconds": 1400, "physical_clock_s_per_arm": 180,
            "return_reserve_s": 120, "cleanup_reserve_s": 300, "rate_usd_per_vm_hour": 19.80,
            "max_compute_and_application_egress_usd": 7.70, "stage_upload_bytes": 4169238545,
            "max_native_bytes": 659456,
            "science_release_sha256": "ba5eb2e98d5c1d27edae1de1eb50bdd18e8ac0c0ea20303deaedf542e4f29693",
            "prepared_input_sha256": "c52fa9e91d27a5cfa861b9ef33dd3c081bb66a67b92c30fe79d20580b3c7d773",
            "descriptor_sha256": "c24c5841f52d31045fc698d421e4ac530dacce253efcf37071da037148f7869f",
            "diagnostic_binary_sha256": "f6b6bf872ffd10b6bced2fa32040e754e4e8cd56b8990dbd52bd0488a8cfad2c",
            "predecessor_owner_sha256": STAGE_HALF_CAP_RELEASE, "predecessor_review_sha256": STAGE_HALF_CAP_REVIEW,
            "predecessor_settlement_sha256": STAGE_HALF_CAP_SETTLEMENT, "preceding_assessment_sha256": STAGE_HALF_CAP_ASSESSMENT})
    require(context[1]["coarse_authority_sha256"] == STAGE_U202_GRANT, "different signed U202 grant")
    return context


def u202_box_summary(result, disposition, evidence):
    note = u202_row_summary(result, disposition, evidence)
    box = result.get("box_outcome")
    if box is None:
        if "native_attempt" in evidence:
            attempt = evidence["native_attempt"]
            local = evidence["partial_gas_rows"]
            return (f"The fine native process exited {attempt['process_exit']}. Signed rank output recovered "
                    f"{len(local['sites'])} local gas rows and {local['density_and_energy_matrix_rows']} matrix rows. "
                    f"The main station history contains {attempt['history_data_rows']['run.csv']} complete updates, "
                    "so the full 88-channel observation remains open.")
        return note
    require(result["status"] == "charged_without_native_measurement" and disposition["error"]
            and box["expected_ranks"] == 368 and set(box["arms"]) == {"stock", "probe"},
            "foreign U202 preliminary box outcome")
    evidence["preliminary_box"] = {
        "passed": box["ordinary_box_passed"], "last_started_arm": box["last_started_arm"],
        "failure": box["failure"], "arms": box["arms"],
    }
    return note + " The separate stock and observer preflight returned a bounded diagnostic."


def include_stage_u202_box(r, assessment_pin, evidence):
    def replay(owner, authority, grant, close_pin, assessment_path, result_pin):
        result = owner.assess(authority, grant, None, close_pin)
        run = assessment_path.parent
        closed = r.doc(run / "financial-close/settled.json", close_pin)
        returned = r.readref(closed["disposition"])["return"]
        if returned and returned.get("box_outcome_sha256"):
            path = run / "box-outcome/box-outcome.json"
            box = r.doc(path, returned["box_outcome_sha256"])
            require(box["expected_ranks"] == 368 and box["ordinary_box_passed"]
                    and set(box["arms"]) == {"stock", "probe"}, "unbound or unsuccessful preflight")
            evidence["preliminary_box"] = {"passed": True, "receipt": r.ref(path)}
        if returned and returned.get("native_exit") != 0 and "stage_exit_sha256" in returned:
            witness = r.doc(run / "stage-exit.json", returned["stage_exit_sha256"])
            entries = r.doc(run / "compact-manifest.json", returned["manifest_sha256"])
            meta = r.doc(run / "captured/manifest.json", entries["manifest.json"]["sha256"])
            archive = r.safe(run / "captured/native-return.zip", entries["native-return.zip"]["sha256"])
            issue = r.doc(run / "stage-issue.json", returned["stage_issue_sha256"])
            occurrence = r.doc(run / "occurrence.json", issue["occurrence"])
            require(issue["grant"] == authority.grant_sha256 and issue["owner_release"] == authority.release_sha256
                    and witness["exit"] == returned["native_exit"] and witness["container_absent"],
                    "foreign fine diagnostic process exit")
            token = hashlib.sha256((authority.grant_sha256 + occurrence["vm_uuid"] +
                                    grant["prepared_input_sha256"]).encode()).hexdigest()
            sys.path.insert(0, str(owner.q.D))
            from bundle import decode, read, unpack
            files = read(archive.read_bytes(), meta, grant["study_method_sha256"], token)
            proc = json.loads(files["process.json"])
            require(proc["session"] == token and proc["rank_count"] == 368
                    and proc["clock_witness_ranks"] <= 368, "foreign fine diagnostic process")
            header, streams, metadata = unpack(files["stderr.bin"], token, proc["rank_count"])
            live = {int(rank): value for rank, value in json.loads(files["processes.json"]).items()}
            require(header["stdout_sha256"] == proc["stdout_sha256"] and header["stdout_bytes"] == proc["stdout_bytes"]
                    and set(metadata) == set(live) == set(range(368))
                    and all(metadata[i][0] == len(streams[i]) and metadata[i][2] == live[i]["pid"] for i in live),
                    "different fine-grid rank stream, native process or output")
            local_rows = decode(streams, "stage35-u202", 368, live)
            evidence["partial_gas_rows"] = {"sites": sorted(local_rows["sites"]), "rank_clocks": len(local_rows["advance_clock_ns_by_rank"]),
                "density_and_energy_matrix_rows": sum(1 + len(eqn["per_neighbor"]) for point in local_rows["sites"].values()
                                                      for eqn in point["equations"].values())}
            evidence["native_attempt"] = {"phase_exit": witness["exit"], "process_exit": proc["exit_code"],
                "elapsed_s": proc["elapsed_s"], "advancing_ranks": proc["clock_witness_ranks"],
                "received_bytes": returned["native_bytes"], "archive": r.ref(archive),
                "history_data_rows": {name: max(0, len(files[name].splitlines()) - 1)
                                      for name in ("run.csv", "history_0.csv", "history_1.csv")}}
        return result

    context = subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_U202_BOX_OWNER,
        release=STAGE_U202_BOX_RELEASE, phase="0.64 / fine choke U202 with bounded preliminary return",
        cells="16764499", mesh="original fine mesh", summarize=u202_box_summary, read_existing=replay, grant_fields={
            "scope": "stage35-fine-u201-one-native-gas-row-bounded-box-return",
            "case": "fine-choke-u201-to-u202-gas-row-with-bounded-box-return",
            "run_id": STAGE_U202_BOX_RUN, "registration_attempt": 255,
            "registration_entry_sha256": STAGE_U202_BOX_ROW, "native_rows": {"u202_observer": 1},
            "box_report_bytes": 4096, "per_box_arm_seconds": 65, "maximum_box_seconds": 150,
            "max_nodes": 1, "physical_clock_s_per_arm": 180, "paid_retries": 0,
            "max_vm_seconds": 1400, "rate_usd_per_vm_hour": 19.80, "max_compute_and_application_egress_usd": 7.70,
            "predecessor_owner_sha256": STAGE_U202_RELEASE, "predecessor_review_sha256": STAGE_U202_REVIEW,
            "predecessor_settlement_sha256": STAGE_U202_SETTLEMENT, "preceding_assessment_sha256": STAGE_U202_ASSESSMENT})
    require(context[1]["coarse_authority_sha256"] == STAGE_U202_BOX_GRANT, "different signed bounded U202 grant")
    return context


def rotor_common_pressure_summary(result, disposition, evidence):
    """Count accepted handbacks in a single continuous stock and changed-pressure trajectory."""
    status = result["status"]
    evidence.update(status=status, formal_score=None)
    if status == "charged_without_native_measurement":
        require("comparison" not in result, "technical close cannot claim a Rotor pressure observation")
        evidence["owner_error"] = result.get("owner_error")
        if "native_issue" in evidence:
            return ("The fine input and native run plan were verified on the allocated machine. "
                    "No complete station measurement returned for either pressure.")
        if "verified_setup" in evidence:
            return ("The independent boot and the pinned stock solver image were verified. The pre-upload platform "
                    "probe did not return a receipt, and neither pressure setting produced a native measurement.")
        return "The allocation closed without a verified Rotor 37 pressure measurement."
    comparison = result["comparison"]
    roles = comparison["stage_measurements"]
    require(comparison["eligible_for_score"] is False and "stock" in roles and set(roles) <= {"stock", "common"},
            "unexpected Rotor pressure role or validation claim")
    stock = roles["stock"]
    require(stock["completed"] == 51 and stock["changed_updates"] == 0 and stock["role"] == "stock",
            "incomplete baseline handback for the Rotor pressure comparison")
    changed = roles.get("common")
    completed = 0
    if changed is not None:
        completed = changed["changed_updates"]
        require(changed["role"] == "common" and type(completed) is int and 1 <= completed <= 200
                and changed["completed"] == 51 + completed, "foreign common-pressure history length")
    expected = ("stock_observation_only" if changed is None else
                "complete_short_observation" if completed == 200 else "partial_short_observation")
    require(status == expected and all(v["official_score"] is None and v["settled"] is False for v in roles.values()),
            "unsupported Rotor common-pressure completion or convergence claim")
    evidence["native_rows"] = {"stock": 51}
    if changed is not None:
        evidence["native_rows"]["common"] = completed
    evidence["port_measurements"] = {role: item["scientific_measurements"] for role, item in roles.items()}
    if changed is None:
        return "The 51-update baseline returned. No changed-pressure endpoint was verified."
    return (f"A single Rotor 37 trajectory returned 51 baseline updates and {completed} updates after "
            "the pressure change. These are engineering measurements at the reported inlet flows.")


def rotor_pressure_account(r, assessment_pin, evidence, *, directory, release_pin, grant_pin, phase, predecessor, fields):
    """Independently replay the signed pressure study, binding its occurrence and immediate predecessor."""
    def replay(owner, authority, grant, close_pin, path, result_pin):
        release = r.doc(directory / "release.json", release_pin)
        staged = r.doc(directory / "stage-inputs.json", release["files"]["stage-inputs.json"])
        checked = owner.assess(authority, grant, staged, close_pin)
        measurement = r.doc(path, result_pin)
        require(checked["result_sha256"] == result_pin and checked["result"] == str(path)
                and checked["settlement"] == measurement["settlement"] and checked["status"] == measurement["status"]
                and checked["official_score"] is None, "different signed Rotor pressure handback")
        issue_path = path.parent / "native-issue.json"
        if directory == ROTOR_RANK_FILE_OWNER and measurement.get("pre_upload_controls"):
            evidence["pre_upload_controls"] = measurement["pre_upload_controls"]
        if directory == ROTOR_PROTECTED_OWNER and not issue_path.exists():
            # Bind the successful setup evidence to the settled machine when the later platform receipt is missing.
            run = path.parent
            boot = r.doc(run / "independent-boot.json", "efb1d3325db779756cc7afe9fc92c010eda3e827c907866327c7e5a552e0530f")
            image = r.doc(run / "stock-image.json", "f19d899e3e993166ff3cb7f78ddd2fd0f2d6151cb68ec0439ff613ea13ebae9a")
            occurrence = r.doc(run / "occurrence.json", boot["occurrence_sha256"])
            close = r.doc(run / "financial-close/settled.json", close_pin)
            original = r.readref(close["verified_owner"])
            require(original["run_id"] == occurrence["run_id"] == grant["run_id"] == boot["azure"]["owner"]
                    and original["vm_uuid"] == occurrence["vm_uuid"] == image["identity"] == boot["azure"]["vmId"]
                    == boot["ssh"]["imds"]["vmId"]
                    and boot["registration_sha256"] == authority.grant_sha256
                    and original["boot_id"] == occurrence["boot_id"] == boot["ssh"]["boot_id"] == image["boot"]
                    and image["image"] == grant["image"] and image["observed"]["os"] == "linux"
                    and image["observed"]["architecture"] == "amd64" and image["image"] in image["observed"]["repo_digests"]
                    and not (run / "pre-upload-platform.json").exists() and not (run / "native-terminal.json").exists()
                    and r.readref(close["disposition"])["return"] is None,
                    "different protected-run setup or a later platform or native return exists")
            evidence["verified_setup"] = {"independent_boot": r.ref(run / "independent-boot.json"),
                "stock_image": r.ref(run / "stock-image.json"), "occurrence": r.ref(run / "occurrence.json"),
                "pre_upload_platform_returned": False}
        if issue_path.exists():
            # The signed assessor above bound this plan to the original boot, input package, and grant.
            evidence["native_issue"] = r.ref(issue_path)
        if "comparison" in measurement:
            hands, histories = {}, {}
            for role, measured in measurement["comparison"]["stage_measurements"].items():
                require(role in ("stock", "common"), "unknown Rotor pressure phase")
                folder = path.parent / ("return-" + role)
                handback = path.parent / (role + "-handback.json")
                hand = r.doc(handback, r.sha(handback))
                ready = r.doc(folder / "ready.json", hand["manifest_sha256"])
                require(hand["result"] == measured, "different measured Rotor pressure handback")
                histories[role] = r.safe(folder / "history.csv", ready["history.csv"]["sha256"]).read_bytes()
                ports = r.safe(folder / "ports.gz", ready["ports.gz"]["sha256"])
                hands[role] = {"handback": r.ref(handback), "history": r.ref(folder / "history.csv"),
                               "original_port_values": r.ref(ports)}
            if "common" in histories:
                require("stock" in histories and histories["common"].startswith(histories["stock"]),
                        "the changed-pressure trajectory does not contain its measured 51-row stock prefix")
            evidence["native_handbacks"] = hands
        if "native_terminal" in measurement:
            terminal = path.parent / "native-terminal.json"
            require(r.doc(terminal, r.sha(terminal)) == measurement["native_terminal"], "different terminal diagnostic")
            evidence["native_terminal"] = r.ref(terminal)
        return measurement

    context = subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=directory, release=release_pin,
        summarize=rotor_common_pressure_summary, read_existing=replay, machine="rotor-37", level="0.64",
        cells="6761892", mesh="original fine mesh", phase=phase, grant_fields={
            **fields, "case": "peak", "native_rows": {"stock": 51, "common": 200}, "max_nodes": 1,
            "max_vm_seconds": 1200, "max_native_seconds_per_arm": 285, "stage_upload_bytes": 1699276394,
            "max_compute_usd": 6.60, "max_native_bytes": 6000000, "rate_usd_per_vm_hour": 19.80})
    _, booking, _, grant = context
    require(booking["coarse_authority_sha256"] == grant_pin, "different signed Rotor pressure grant")
    require(grant["settlement"] == r.ref(predecessor)
            and grant["predecessor_settlement_sha256"] == grant["settlement"]["sha256"],
            "different preceding signed close before the Rotor common-pressure occurrence")
    return context


def include_rotor_common_pressure(r, assessment_pin, evidence):
    return rotor_pressure_account(r, assessment_pin, evidence, directory=ROTOR_COMMON_OWNER,
        release_pin=ROTOR_COMMON_RELEASE, grant_pin=ROTOR_COMMON_GRANT,
        predecessor=STAGE_U202_BOX_OWNER / STAGE_U202_BOX_RUN / "financial-close/settled.json",
        phase="0.64 / fine peak at the common outlet pressure", fields={
            "scope": "rotor37-fine-u303-common-pressure-hold", "registration_attempt": 165,
            "registration_entry_sha256": ROTOR_COMMON_ROW, "issue_id": ROTOR_COMMON_ISSUE, "run_id": ROTOR_COMMON_RUN,
            "study_method_sha256": "2e144e06cdcccedf26a010d3c7500fe253eb133a72a62ae7cece4d5684b4d901"})


def include_rotor_protected_pressure(r, assessment_pin, evidence):
    return rotor_pressure_account(r, assessment_pin, evidence, directory=ROTOR_PROTECTED_OWNER,
        release_pin=ROTOR_PROTECTED_RELEASE, grant_pin=ROTOR_PROTECTED_GRANT,
        predecessor=ROTOR_COMMON_OWNER / ROTOR_COMMON_RUN / "financial-close/settled.json",
        phase="0.64 / fine peak at the common outlet pressure, protected owner", fields={
            "scope": "rotor37-fine-u303-common-pressure-hold-protected-owner", "registration_attempt": 166,
            "registration_entry_sha256": ROTOR_PROTECTED_ROW, "issue_id": ROTOR_PROTECTED_ISSUE,
            "run_id": ROTOR_PROTECTED_RUN,
            "study_method_sha256": "ba63d4af0544869d41c2685e1b9e4f414359617896961b575bca4ea84c228c9b"})


def include_rotor_rank_file_pressure(r, assessment_pin, evidence):
    return rotor_pressure_account(r, assessment_pin, evidence, directory=ROTOR_RANK_FILE_OWNER,
        release_pin=ROTOR_RANK_FILE_RELEASE, grant_pin=ROTOR_RANK_FILE_GRANT,
        predecessor=ROTOR_PROTECTED_OWNER / ROTOR_PROTECTED_RUN / "financial-close/settled.json",
        phase="0.64 / fine peak at the common outlet pressure, per-rank preflight", fields={
            "scope": "rotor37-fine-u303-common-pressure-hold-rank-file-owner", "registration_attempt": 168,
            "registration_entry_sha256": "ab05485ab81132f34f3251ac8db6000f2c8b6dd56a7aea1e451a3255d0fd1527",
            "issue_id": "42b69421-331c-54c8-a5c1-cc6d5a88ceaa", "run_id": ROTOR_RANK_FILE_RUN,
            "study_method_sha256": "d370ac9812ac2b42ff45be772c42c729194fac73929d8bf443f4738f65648462"})


def include_stage_gas_stream(r, assessment_pin, evidence):
    return subsequent_stage_diagnostic(r, assessment_pin, evidence, directory=STAGE_GAS_STREAM_OWNER,
        release=STAGE_GAS_STREAM_RELEASE, phase="0.64 / fine peak gas update with separate rank streams",
        cells="16764499", mesh="original fine mesh", summarize=gas_stream_summary, read_existing=read_settled_gas_stream,
        grant_fields={
            "scope": STAGE_GAS_STREAM_SCOPE, "case": "fine-peak-fifth-gas-row-separate-stream",
            "registration_attempt": 207, "registration_entry_sha256": STAGE_GAS_STREAM_ROW,
            "science_release_sha256": "6ffe370a630e6fcbe544f9327d0a5a3ce2bb798e7154721c95d753e9a2ca7b38",
            "prepared_input_sha256": "f3c97ebc141db728986f3fd2445aa078747d455a36ae3ef7dc4c26b41dcb45e0",
            "target_control_sha256": "d7fb64ec75d4641333b5cbc2a9969d3d4cafdd588350b125788d45b984fdea69",
            "diagnostic_binary_sha256": STAGE_FIFTH_GAS_ELF, "native_rows": {"candidate": 5},
            "live_target_roles": ["reporter_healthy"], "target_max_seconds": 70, "target_remote_seconds": 100,
            "max_nodes": 1, "physical_clock_s_per_arm": 220, "max_vm_seconds": 1349, "max_native_bytes": 8388608,
            "max_compute_and_application_egress_usd": 7.42, "predecessor_review_sha256": STAGE_FIFTH_GAS_REVIEW,
            "predecessor_owner_sha256": STAGE_FIFTH_GAS_RELEASE, "predecessor_settlement_sha256": STAGE_FIFTH_GAS_SETTLEMENT})


def target_time_control(target):
    """Keep the actual preliminary native arms distinct from the subsequent Stage candidate."""
    record = target["wire"]["record"]
    matched = record["historical_match"]
    source = "archived_193" if matched else "same_boot_fallback"
    roles = {"reporter_healthy", "reporter_damaged"} if matched else {"reporter_healthy", "reporter_damaged", "stock_healthy"}
    require(target["status"] == "verified" and target["formal_score"] is None
            and type(matched) is bool and record["reference_receipt_sha256"] == STAGE_RHS_CONTROL
            and record["healthy_reference"] == source and set(record["runs"]) == roles,
            "different original target reference or preliminary native roles")
    return {"healthy_reference": source, "native_roles": sorted(roles)}


def rhs_location_note(result, evidence, fallback, *, report_transport_exit=False):
    """Expose the settled owner's observation separately from the financial and temperature decisions."""
    diag = result.get("candidate_diagnostic")
    target = result.get("target_control")
    if target is not None:
        require(diag is None and result["status"] == "charged_without_scientific_claim"
                and target["status"] == "refused_before_stage_input", "inconsistent pre-bulk refusal")
        evidence.update(status="paid_target_control_refused", stage_candidate_started=False,
                        target_control={"status": target["status"], "sha256": target["sha256"], "reason": target["reason"]})
        note = "The target control stopped before the Stage 35 inputs were transferred. No Stage solver measurement was made."
        wire = target.get("wire")
        if report_transport_exit and isinstance(wire, dict) and set(wire) == {"transport_exit"}:
            code = wire["transport_exit"]
            reasons = {122: "combined stdout and stderr exceeded 262144 bytes", 123: "bootstrap command exited nonzero"}
            if type(code) is int and code in reasons:
                require(target["reason"] == "ValueError: Target transport: " + reasons[code],
                        "different target transport exit and verified refusal")
                evidence["target_control"]["transport_exit"] = code
                note += f" The outer transport reported code {code} ({reasons[code]})."
        return note
    if diag is None:
        return fallback
    step = fixed_step_summary(diag)
    evidence["fixed_step"] = step
    raw = diag["rhs_location"]
    status = raw["status"]
    summary = {"status": status}
    evidence["rhs_location"] = summary
    if status in ("invalid", "unobserved"):
        if "reason" in raw:
            summary["reason"] = raw["reason"]
        require(not step["full_endpoint_available"] or status == "unobserved", "invalid RHS marker credited on an endpoint")
        if status == "invalid":
            return "The native residual report could not identify a verified equation or point. " + fallback
        return fallback
    require(status in ("located", "no_owned_rhs_witness") and diag["status"] == "native_nonzero_with_diagnostic"
            and raw["ranks_with_observed_executable"] == raw["advancing_unique_ranks"] == 368
            and raw["formal_score"] is None and raw["same_boot_stock"] is False,
            "native residual witness lacks an observed nonzero exit and core proof")
    summary.update({key: raw[key] for key in ("zone", "solver", "equation", "component", "outer", "inner",
                                              "owned_nan_count", "same_failure_window_as_191")})
    if status == "no_owned_rhs_witness":
        require(raw["owned_nan_count"] == 0 and "gid" not in raw, "empty RHS witness contains a local point")
        return f"The solver stopped in zone {raw['zone']}, equation {raw['equation']}, with no owned NaN residual identified."
    require(type(raw["gid"]) is int and raw["gid"] >= 0 and 0 <= raw["owner_rank"] < 368
            and raw["owned_nan_count"] > 0, "RHS witness lacks a valid owned point")
    summary.update(gid=raw["gid"], owner_rank=raw["owner_rank"])
    return (f"Native failure after {step['observed_complete_updates']} complete updates. "
            f"Zone {raw['zone']}, {raw['solver']} equation {raw['equation']}, point {raw['gid']} "
            f"on rank {raw['owner_rank']} had a non-finite residual.")


def sst_control(r, owner, run, settlement, grant, evidence):
    """Re-read the Delft arithmetic and bind the verified pre-transfer control to this closed VM."""
    target = run / "target-control.json"
    if not target.is_file() or json.loads(target.read_bytes()).get("status") != "verified":
        return
    occurrence = owner.s.read(run / "occurrence.json")
    settled_owner = r.readref(settlement["verified_owner"])
    require(all(occurrence[k] == settled_owner[k] for k in ("vm_uuid", "boot_id", "known_hosts_sha256")),
            "SST control and settled VM differ")
    pin = owner.s.prebulk.verify_saved(run, occurrence, owner.s, owner.transport.verify_upload)
    saved = r.doc(target, pin)
    request = r.doc(run / "target-control-issue.json", saved["issue_sha256"])
    require(request["grant_sha256"] == r.ref(run / "grant.json")["sha256"] and
            request["row"] == grant["registration_entry_sha256"] and request["prebulk_release_sha256"] == grant["prebulk_release_sha256"],
            "unbound SST control admission")
    terms = owner.s.prebulk.verify(saved["wire"], request)
    require(terms["active_ranks"] == 368 and terms["sites"] == [5653, 5655] and terms["outers"] == [0, 1] and
            terms["operators"] == {"conv": 16, "visc": 16, "source": 4} and terms["all_inputs_and_outputs_finite"] is True,
            "incomplete 368-core Delft control")
    evidence["target_control"] = {**r.ref(target), **target_time_control(saved), "status": "verified_before_stage_input",
                                  "delft_terms": {k: terms[k] for k in ("active_ranks", "sites", "outers", "operators",
                                      "tagged_lines", "typed_bytes", "typed_sha256", "maximum_absolute_term_error")}}


def sst_term_note(diagnostic, evidence, fallback):
    """Report local equation evidence without turning the short return into a full-case validation."""
    terms = diagnostic["rhs_location"]["sst_k_terms"]
    status = terms["status"]
    summary = {"status": status}
    evidence["sst_k_terms"] = summary
    if status in ("unobserved", "unassessed"):
        summary["reason"] = terms["reason"]
        return fallback + " The targeted SST terms could not be assessed."
    expected = {(outer, gid) for outer in (4, 5) for gid in (8907632, 6702244)}
    snapshots, incomplete = terms["snapshots"], terms["incomplete"]
    ids = [(row["outer"], row["gid"]) for row in [*snapshots, *incomplete]]
    expected_status = "complete_targeted_rows" if not incomplete else ("partial_targeted_rows" if
                      snapshots or any(row["owner"] is not None for row in incomplete) else "no_targeted_rows")
    require(terms["active_ranks"] == terms["distinct_advancing_cores"] == 368 and len(ids) == 4 and set(ids) == expected
            and status == expected_status and terms["raw_log_sha256"] == diagnostic["rhs_location"]["whole_log_sha256"],
            "incomplete or foreign SST site evidence")
    observations = [{"outer": v["outer"], "gid": v["gid"], "rank": v["rank"],
                     "first_nonfinite_operation": v["first_nonfinite_observed_operation"]} for v in snapshots]
    summary.update(raw_log_sha256=terms["raw_log_sha256"], complete_site_updates=observations,
                   partial_site_updates=[{k:v[k] for k in ("outer","gid","owner","observed_nonfinite")} for v in incomplete],
                   same_first_failure_and_prefix_as_194=terms["same_first_failure_and_prefix_as_194"],
                   nonfinite_stages=terms["nonfinite_stages"])
    first = next((v for v in observations if v["first_nonfinite_operation"]), None)
    if first:
        op = first["first_nonfinite_operation"]
        return (fallback + f" At outer iteration {first['outer']}, point {first['gid']} first recorded a nonfinite "
                f"{op['kind']} contribution or accumulator (point {op['other']}).")
    return fallback + f" The SST observer returned {len(snapshots)} of 4 complete point/update records."


def fine_capture_account(r, assessment_pin, evidence, *, directory, release, registration, attempt,
                         previous_settlement, phase, owner_source):
    """Join a signed candidate-only fine-grid occurrence to its own native outcome and predecessor."""
    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == owner.s.SCOPE
                and disposition["official_score"] is None and closed["held_vm_h"] == 0, "foreign candidate disposition")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"), disposition=closed["disposition"],
                        formal_score=None, same_boot_stock=False, stock_reference_sha256=grant["stock_reference_sha256"])
        if not assessment_pin:
            evidence["status"] = "paid_awaiting_assessment"
            return "The candidate-only allocation closed. Its diagnostic evidence awaits independent review."
        path = run / "scientific-result.json"
        result = r.doc(path, assessment_pin)
        auth = SimpleNamespace(grant_sha256=booking["coarse_authority_sha256"], public_key_sha256=HOLD_PUBLIC,
                               release_sha256=release)
        with capture_reader_imports(directory):
            verified = owner.assess(auth, grant, None, settlement_pin)
        require(result == json.loads(json.dumps(verified, allow_nan=False)), "different candidate diagnostic assessment")
        if result["status"] == "completed_candidate_only":
            require(disposition["error"] is None and closed["owner_error"] is None and not closed["overrun_s"]
                    and disposition["return"]["roles"] == ["candidate"], "incomplete paid candidate claimed as a successful endpoint")
        evidence["assessment"] = r.ref(path)
        note = capture_outcome(result, evidence)
        if attempt in (195, 196):
            with capture_reader_imports(directory):
                sst_control(r, owner, run, closed, grant, evidence)
            note = rhs_location_note(result, evidence, note, report_transport_exit=attempt == 196)
            if "candidate_diagnostic" in result:
                require(evidence.get("target_control", {}).get("status") == "verified_before_stage_input",
                        "Stage SST measurements require the independent Delft control")
                return sst_term_note(result["candidate_diagnostic"], evidence, note)
            return note
        if attempt in (193, 194):
            if "candidate_diagnostic" in result:
                native = r.doc(run / "native-issue.json", result["capture"]["custody"]["native-issue.json"])
                target = r.doc(run / "target-control.json", native["target_control_sha256"])
                require(target["status"] == "verified" and native["diagnostic_binary_sha256"] == grant["diagnostic_binary_sha256"],
                        "different target control or instrumented native child")
                evidence["target_control"] = {"status": "verified_before_stage_input", **r.ref(run / "target-control.json")}
                if attempt == 194:
                    evidence["target_control"].update(target_time_control(target))
            return rhs_location_note(result, evidence, note)
        if attempt == 191 and "candidate_diagnostic" in result:
            step = fixed_step_summary(result["candidate_diagnostic"])
            evidence["fixed_step"] = step
            return f"Fixed-CFL comparison: {step['observed_complete_updates']} verified updates. " + note
        return note

    with capture_reader_imports(directory if attempt in (195, 196) else None):
        context = include_diagnostic(r, directory, release, {"candidate": 8},
                                     phase, None, describe=describe,
                                     machine="stage-35", level="public-short", mesh_cells="16764499",
                                     owner_source=owner_source)
    _, booking, run, grant = context
    require(run == directory / grant["run_id"] and booking["coordinator_public_sha256"] == HOLD_PUBLIC
            and r.ref(run / "grant.json")["sha256"] == booking["coarse_authority_sha256"]
            and grant["registration_attempt"] == attempt and grant["registration_entry_sha256"] == registration
            and grant["formal"] is False and grant["same_boot_stock"] is False
            and grant["predecessor_settlement_sha256"] == previous_settlement, "unexpected fine candidate grant")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"))
    if attempt in (193, 194, 195, 196):
        expected_bytes = {193: 12_390_409, 194: 12_391_038, 195: 12_397_360, 196: 12_397_360}[attempt]
        if attempt in (195, 196):
            case = "fine-mature-peak-sst-term-replay" if attempt == 195 else "fine-mature-peak-sst-return-recovery"
            if directory == STAGE_SST_RETRY_OWNER:
                case = "fine-mature-peak-sst-return-admission-retry"
            require(grant["prebulk_release_sha256"] == STAGE_SST_KIT and grant["case"] == case,
                    "different SST pre-transfer kit or case")
        if attempt == 196:
            scope = "stage35-fine-peak-sst-return-recovery"
            if directory == STAGE_SST_RETRY_OWNER:
                scope = "stage35-fine-peak-sst-return-admission-retry"
                require(grant["original_owner_sha256"] == STAGE_SST_RETURN_RELEASE
                        and grant["preceding_no_create_grant_sha256"] == "cb8635666426f506ebf67316b1ee888f255416a3c81cdb1853a0c9a31ef8e809"
                        and grant["paid_predecessor_settlement_sha256"] == STAGE_SST_SETTLEMENT,
                        "different administrative predecessor or prior paid balance")
                evidence.update(preceding_no_create_settlement_sha256=previous_settlement,
                                paid_predecessor_settlement_sha256=STAGE_SST_SETTLEMENT)
            require(grant["scope"] == scope
                    and grant["science_release_sha256"] == STAGE_SST_RETURN_SCIENCE
                    and grant["target_output_bytes"] == 262144 and grant["max_control_bytes"] == 1048576,
                    "different SST return recovery scope, release or byte allowance")
            package = r.doc(directory.parent / "release.json", STAGE_SST_RETURN_SCIENCE)
            earlier = r.doc(STAGE_SST_OWNER.parent / "release.json", package["previous_release"])
            require(package["previous_settlement"] == STAGE_SST_SETTLEMENT and len(package["files"]) == 22
                    and package["files"] == earlier["files"] and
                    package["base_binary_sha256"] == earlier["base_binary_sha256"] == grant["binary_sha256"] and
                    package["files"]["instrumented/SU2_CFD"] == package["diagnostic_binary_sha256"] ==
                    earlier["diagnostic_binary_sha256"] == grant["diagnostic_binary_sha256"],
                    "different SST Stage inputs or instrumented executable")
            evidence.update(target_output_bytes=grant["target_output_bytes"], max_control_bytes=grant["max_control_bytes"],
                            stage_input_files_verified=len(package["files"]))
        require(grant["binary_sha256"] != grant["diagnostic_binary_sha256"] and grant["prebulk_upload_bytes"] == expected_bytes,
                "wrong instrumented executable or pre-bulk scope")
        evidence.update(base_binary_sha256=grant["binary_sha256"], diagnostic_binary_sha256=grant["diagnostic_binary_sha256"],
                        prebulk_release_sha256=grant["prebulk_release_sha256"], qualification_sha256=grant["qualification_sha256"])
        if attempt in (194, 195, 196):
            require(grant["original_target_sha256"] == STAGE_RHS_CONTROL and grant["target_seconds"] == 200,
                    "different predecessor target or target-control allowance")
            evidence.update(original_target_sha256=STAGE_RHS_CONTROL, target_control_max_seconds=grant["target_seconds"])
    return context


def stage_limiter_account(r, assessment_pin, evidence, directory, release, registration, attempt, previous, phase):
    fine = attempt == 187
    def describe(r, owner, run, closed, disposition, settlement_pin):
        require(disposition["run_id"] == run.name and disposition["scope"] == owner.s.SCOPE
                and disposition["official_score"] is None and closed["held_vm_h"] == 0,
                "foreign Stage 35 mature-limiter disposition")
        evidence.update(settlement=r.ref(run / "financial-close/settled.json"), disposition=closed["disposition"],
                        formal_score=None)
        args = SimpleNamespace(grant_sha256=booking["coarse_authority_sha256"], public_key_sha256=HOLD_PUBLIC,
                               release_sha256=release)
        if disposition["error"] is not None or closed["owner_error"] is not None or closed["overrun_s"]:
            require(not assessment_pin, "scientific claim after an incomplete Stage 35 return")
            evidence["status"] = "paid_without_scientific_result"
            if fine:
                own = r.doc(run / "owner/owner.json", closed["verified_owner"]["sha256"])
                require(own["run_id"] == run.name, "foreign fine owner failure")
                recovered = fine_aborted_stock(r, owner, run, grant, args, settlement_pin, disposition["error"], evidence)
                if recovered:
                    require(own.get("native_issued_utc") is not None, "stock handback before fine native issue")
                    return recovered
                if own.get("native_issued_utc") is None:
                    evidence["status"] = "paid_before_native_issue"
                    return "The paid fine-grid diagnostic closed before either solver arm was issued."
            return "The paid diagnostic stopped before an eligible scientific handback. Its disposition records the failure."

        returned = disposition["return"]
        roles = tuple(returned["roles"])
        require(roles in (("stock",), ("stock", "candidate")) and returned["formal_score"] is None,
                "unexpected Stage 35 returned roles")
        evidence.update(returned_roles=list(roles), native_bytes=returned["native_bytes"])
        if not assessment_pin:
            evidence["status"] = "paid_awaiting_assessment"
            return f"The Stage 35 diagnostic returned {', '.join(roles)}. Independent physical review is pending."

        path = run / "scientific-result.json"
        result = r.doc(path, assessment_pin)
        # Require both sealed files before invoking the frozen verifier. Its assessment is idempotent
        # on an existing result and rechecks VM identity, native files, the conditional branch and all physics.
        require((run / "independent-vm.json").is_file(), "missing independent Stage 35 VM identity")
        verified = owner.assess(args, grant, None, settlement_pin)
        require(verified["result_sha256"] == assessment_pin and verified["settlement"] == evidence["settlement"]
                and verified["formal_score"] is None and result["enrollment"] == registration
                and set(result["data"]) == set(roles) and result["production_qualified"] is False,
                "foreign Stage 35 mature-limiter assessment")
        if fine:
            evidence["assessment"] = r.ref(path)
            return fine_limiter_outcome(result, returned, verified, evidence)
        require(result["continuous_U8001_identified"] is False, "foreign Stage 35 mature-limiter assessment")
        heat = result["mature_thermal"]
        paired = "candidate" in roles
        require(verified["status"] == ("two_registered_arms" if paired else "original_did_not_reproduce_candidate_withheld")
                and ("full_recovery" in heat) == paired
                and all(len(result["data"][role]["native"]) == 8 for role in roles), "incomplete Stage 35 thermal handback")
        evidence.update(status=verified["status"], assessment=r.ref(path), native_rows=dict.fromkeys(roles, 8),
                        stock_cold_counts=heat["stock_cold_counts"], stock_zone_minima_K=heat["stock_zone_minima_K"],
                        persisting_original_rotor_ids=heat["stock_trigger"]["persisting_original_rotor_ids"])
        if not paired:
            return "Stock completed eight updates. Both original rotor tips reached at least 100 K. The conditional limiter was untested."
        evidence.update(candidate_cold_counts=heat["candidate_cold_counts"], full_thermal_recovery=heat["full_recovery"],
                        candidate_zone_minima_K=heat["candidate_zone_minima_K"], per_original_tip=heat["per_original_tip"])
        counts = heat["candidate_cold_counts"]
        return (f"Stock and limiter each completed eight updates. The limiter ended with {counts[0]} rotor and "
                f"{counts[1]} stator points below 100 K. The mature peak operating case remains open.")

    candidate_key = "candidate_if_original_repeats_and_time" if fine else "candidate_if_original_repeats"
    context = include_diagnostic(r, directory, release, {"stock": 8, candidate_key: 8},
                                 phase, None, describe=describe,
                                 machine="stage-35", level="public-short", mesh_cells="16764499" if fine else "4380059",
                                 mesh_note="original fine mesh" if fine else "original coarse mesh",
                                 owner_source="fine_owner.py" if fine else "owner.py")
    _, booking, run, grant = context
    if attempt == 182:
        require(run == directory / STAGE_MATURE_RUN and booking["coarse_authority_sha256"] == STAGE_MATURE_GRANT,
                "different original Stage 35 limiter occurrence")
    else:
        # The frozen successor registers one permanent issue and authenticates its external signature.
        require(run == directory / grant["run_id"] and run.name != STAGE_MATURE_RUN
                and r.ref(run / "grant.json")["sha256"] == booking["coarse_authority_sha256"],
                "different Stage 35 platform retry occurrence")
    require(booking["coordinator_public_sha256"] == HOLD_PUBLIC and grant["registration_attempt"] == attempt
            and grant["registration_entry_sha256"] == registration and grant["formal"] is False
            and grant["predecessor_settlement_sha256"] == previous, "unexpected Stage 35 mature-limiter grant or predecessor")
    evidence.update(run_id=run.name, grant=r.ref(run / "grant.json"))
    return context


def verify_no_create(r, context, pin):
    book, issue, run, grant = context
    path = book.BOOK / (grant["reservation_id"] + ".settled.json")
    settled = r.doc(path, pin)
    cp, _, charge, _, ids = book.charged(run, grant, issue["coarse_authority_sha256"], settled)
    require(ids is None and charge["no_create"] is True and charge["inclusive_s"] == charge["actual_usd"] == 0,
            "no-create claim conflicts with a paid allocation")
    warm_scope = grant.get("scope") in (STAGE_WARM21_SCOPE, STAGE_HALF_CAP_SCOPE)
    if warm_scope:
        require((run / "disposition.json").is_file(), "warm restart missing original no-create disposition")
    result = {"status": "no_create", "reservation_settlement": r.ref(path), "charge": r.ref(cp),
              "charged_seconds": 0, "formal_score": None}
    if (warm_scope or grant.get("scope") in ("stage35-fine-peak-sst-return-recovery",
            "stage35-fine-peak-sst-return-admission-retry", STAGE_PRESSURE_SCOPE, STAGE_FIFTH_GAS_SCOPE,
            STAGE_GAS_STREAM_SCOPE)) and (run / "disposition.json").is_file():
        ref = r.ref(run / "disposition.json")
        outcome = r.readref(ref)
        require(outcome["run_id"] == grant["run_id"] and outcome["scope"] == grant["scope"]
                and outcome["no_create"] is True and outcome["return"] is None and outcome["official_score"] is None
                and outcome["charge"] == settled["charge"] and charge["create_sent"] is False
                and not any((run / name).exists() for name in ("occurrence.json", "pre-upload-platform.json",
                            "target-control-issue.json", "upload-start.json", "native-issue.json", "captured")),
                "no-create disposition conflicts with target or Stage activity")
        result.update(disposition=ref, owner_error=outcome["error"])
        if grant["scope"] == STAGE_PRESSURE_SCOPE:
            result["pressure_arms_started"] = False
        elif warm_scope:
            result["warm_continuation_started"] = False
        elif grant["scope"] in (STAGE_FIFTH_GAS_SCOPE, STAGE_GAS_STREAM_SCOPE):
            result.update(gas_row_candidate_started=False, target_control_started=False)
        else:
            result.update(stage_candidate_started=False, target_control_started=False)
    return result


def verify_fine_hold(evidence, held, paid, *, machine=None):
    expected_machine = evidence.get("machine", "stage-35") if machine is None else machine
    require(expected_machine in ("stage-35", "rotor-37")
            and not paid and len(held) == 1 and held[0]["machine"] == expected_machine
            and held[0]["reservation_id"] == evidence["reservation_id"]
            and held[0]["max_vm_seconds"] == evidence["max_vm_seconds"],
            "fine reservation differs from signed book")


def stage35_outcomes(five, fine, handback):
    require(set(five["cases"]) == set(SLOTS.values()) - {"0.64/peak"}, "unexpected earlier case roster")
    require(handback["slot"] == fine["slot"] == "0.64/peak"
            and fine["terminal_sha256"] == handback["terminal_sha256"], "fine terminal mismatch")
    require(all(fine["limits"][metric] == 0.001 for metric in (*METRICS, "interface_axial_momentum", "interface_tangential_momentum")), "interface limits changed")
    # Authenticate the recorded D133 limits above. Judge current status using the maintained Stage 35 check.
    results = {}
    for slot, case in (five["cases"] | {fine["slot"]: fine}).items():
        mass, energy = (case["relative_defects"][metric] for metric in METRICS)
        axial = case["relative_defects"]["interface_axial_momentum"]
        tangential = case["relative_defects"]["interface_tangential_momentum"]
        require(all(math.isfinite(value) and value >= 0 for value in (mass, energy, axial, tangential)),
                f"{slot} invalid station defect")
        passed = mass <= STATION_LIMITS["mass"] and energy <= STATION_LIMITS["energy"]
        results[slot] = {"mass": mass, "energy": energy, "axial": axial, "tangential": tangential,
                         "passed_both": passed, "passed_all": passed and axial <= MOMENTUM_LIMITS["axial"]
                         and tangential <= MOMENTUM_LIMITS["tangential"]}
    return results


def m9(source):
    return next(m for m in tomllib.loads(source)["milestone"] if m["id"] == "M9")


def preserve_benchmark_rows(source, predecessor):
    """A cost refresh may add M9 evidence while retaining later M10 benchmark editions."""
    def section(text):
        parts = text.split("[[milestone]]")
        matches = [part for part in parts if '\nid = "M10"\n' in part]
        require(len(matches) == 1, "expected exactly one M10 benchmark section")
        return parts, matches[0]

    parts, base = section(source)
    _, reviewed = section(predecessor)
    original = tomllib.loads("[[milestone]]" + base)["milestone"][0]
    published = tomllib.loads("[[milestone]]" + reviewed)["milestone"][0]
    old_rows = original["evidence"]["rows"]
    new_rows = published["evidence"]["rows"]
    require(new_rows[:len(old_rows)] == old_rows and
            all(len(row) == len(original["evidence"]["columns"]) for row in new_rows) and
            len({row[0] for row in new_rows}) == len(new_rows),
            "historical M10 benchmark rows changed or run IDs repeat")
    original["evidence"]["rows"] = new_rows
    require(original == published, "unexpected change outside M10 benchmark rows")
    parts[parts.index(base)] = reviewed
    return "[[milestone]]".join(parts), len(new_rows)


def annotated(source, predecessor, outcomes):
    old = m9(predecessor)["pending"]
    for historical in (LEGACY, D133, D135, D136):
        if old.startswith(historical):
            old = CURRENT + old.removeprefix(historical)
            break
    require(old.startswith(CURRENT), "new scientific status needs review before publishing")
    raw = m9(source)
    sections = source.split("[[milestone]]")
    section, = (s for s in sections if '\nid = "M9"\n' in s)
    lines = []
    expected = deepcopy(raw)
    expected["pending"] = old
    evidence = expected["evidence"]
    evidence["columns"].append(COLUMN)
    rows = iter(evidence["rows"])
    seen = []
    for line in section.splitlines(keepends=True):
        if line.startswith("pending = "):
            line = "pending = " + json.dumps(old, ensure_ascii=False) + "\n"
        elif line.startswith("columns = "):
            line = "columns = " + json.dumps(evidence["columns"], ensure_ascii=False) + "\n"
        elif line.startswith("  ["):
            row = next(rows)
            require(row == json.loads(line.strip().removesuffix(",")), "allocation row is out of order")
            slot = SLOTS.get(tuple(row[:2]))
            if slot:
                seen.append(slot)
            label = "—"
            if slot:
                result = outcomes[slot]
                status = "pass" if result["passed_all"] else "fail"
                defects = " / ".join(f"{100 * result[key]:.5f}" for key in ("mass", "energy", "axial", "tangential"))
                label = f"{slot.partition('/')[2]}: {defects} ({status})"
            row.append(label)
            line = "  " + json.dumps(row, ensure_ascii=False) + ",\n"
        lines.append(line)
    require(next(rows, None) is None and sorted(seen) == sorted(outcomes), "missing or duplicated allocation")
    sections[sections.index(section)] = "".join(lines)
    merged = "[[milestone]]".join(sections)
    require(m9(merged) == expected, "unexpected ledger change")
    return merged


def verify_appended_charge(previous, current, occurrence):
    """Require the original baseline, every published expense, and exactly one new occurrence."""
    require(all(current[k] == previous[k] for k in ("source_26", "typed_base_26", "fine_handback")),
            "different original expense or operating-point evidence")
    new_rows = [row for row in current["subsequent_charges"] if row["occurrence_id"] == occurrence]
    earlier = [row for row in current["subsequent_charges"] if row["occurrence_id"] != occurrence]
    require(earlier == previous["subsequent_charges"] and len(new_rows) == 1
            and current["paid_count"] == previous["paid_count"] + 1,
            "closed diagnostic must append one charge and preserve every earlier row")


def stage(args):
    if any(getattr(args, "include_" + name, False) for name in RESERVATION_ACCOUNTS):
        with historical_station_view(ROOT, STAGE_FINE_OWNER.parent):
            return _stage(args)
    return _stage(args)


def _stage(args):
    r = reconciler()
    rank_file_pressure = getattr(args, "include_rotor_rank_file_pressure", False)
    protected_pressure = getattr(args, "include_rotor_protected_pressure", False) or rank_file_pressure
    common_pressure = getattr(args, "include_rotor_common_pressure", False) or protected_pressure
    u202_box = getattr(args, "include_stage_u202_box", False) or common_pressure
    u202 = getattr(args, "include_stage_u202_row", False) or u202_box
    half_cap = getattr(args, "include_stage_half_cap", False) or u202
    warm21 = getattr(args, "include_stage_warm21", False) or half_cap
    gas_stream = getattr(args, "include_stage_gas_stream", False) or warm21
    fifth_gas = getattr(args, "include_stage_fifth_gas_row", False) or gas_stream
    pressure_pair = getattr(args, "include_stage_peak_pressure_pair", False) or fifth_gas
    sst_retry = getattr(args, "include_stage_sst_admission_retry", False) or pressure_pair
    sst_return = getattr(args, "include_stage_sst_return_recovery", False) or sst_retry
    sst = getattr(args, "include_stage_sst_term_replay", False) or sst_return
    target_time = getattr(args, "include_stage_target_time_recovery", False) or sst
    rhs_location = getattr(args, "include_stage_rhs_location", False) or target_time
    fixed_cfl = getattr(args, "include_stage_fixed_cfl", False) or rhs_location
    capture = getattr(args, "include_stage_candidate_capture", False) or fixed_cfl
    fine_limiter = getattr(args, "include_stage_fine_limiter", False) or capture
    runtime = getattr(args, "include_stage_runtime_repair", False) or fine_limiter
    platform = getattr(args, "include_stage_platform_retry", False) or runtime
    mature = getattr(args, "include_stage_mature_limiter", False) or platform
    shared = getattr(args, "include_shared_state", False) or mature
    contact = getattr(args, "include_contact_pair", False) or shared
    hold = getattr(args, "include_pressure_hold", False) or contact
    accounts = []
    for key, enabled, occurrence, reader in (
            ("pressure_hold", hold, HOLD_RUN, include_pressure_hold),
            ("contact_pair", contact, CONTACT_RUN, include_contact_pair),
            ("shared_state", shared, SHARED_RUN, include_shared_state),
            ("stage_mature_limiter", mature, STAGE_MATURE_RUN, include_stage_mature_limiter),
            ("stage_platform_retry", platform, None, include_stage_platform_retry),
            ("stage_runtime_repair", runtime, None, include_stage_runtime_repair),
            ("stage_fine_limiter", fine_limiter, None, include_stage_fine_limiter),
            ("stage_candidate_capture", capture, None, include_stage_candidate_capture),
            ("stage_fixed_cfl", fixed_cfl, None, include_stage_fixed_cfl),
            ("stage_rhs_location", rhs_location, None, include_stage_rhs_location),
            ("stage_target_time_recovery", target_time, None, include_stage_target_time_recovery),
            ("stage_sst_term_replay", sst, None, include_stage_sst_term_replay),
            ("stage_sst_return_recovery", sst_return, None, include_stage_sst_return_recovery),
            ("stage_sst_admission_retry", sst_retry, None, include_stage_sst_admission_retry),
            ("stage_peak_pressure_pair", pressure_pair, None, include_stage_peak_pressure_pair),
            ("stage_fifth_gas_row", fifth_gas, None, include_stage_fifth_gas_row),
            ("stage_gas_stream", gas_stream, None, include_stage_gas_stream),
            ("stage_warm21", warm21, None, include_stage_warm21),
            ("stage_half_cap", half_cap, STAGE_HALF_CAP_RUN, include_stage_half_cap),
            ("stage_u202_row", u202, STAGE_U202_RUN, include_stage_u202_row),
            ("stage_u202_box", u202_box, STAGE_U202_BOX_RUN, include_stage_u202_box),
            ("rotor_common_pressure", common_pressure, ROTOR_COMMON_RUN, include_rotor_common_pressure),
            ("rotor_protected_pressure", protected_pressure, ROTOR_PROTECTED_RUN, include_rotor_protected_pressure),
            ("rotor_rank_file_pressure", rank_file_pressure, ROTOR_RANK_FILE_RUN, include_rotor_rank_file_pressure)):
        assessed = getattr(args, key + "_result_sha256", None)
        zero = getattr(args, key + "_no_create_sha256", None)
        require((not assessed and not zero) or (enabled and bool(assessed) != bool(zero)),
                f"select the {key} account and one compatible receipt")
        if enabled:
            accounts.append((key, occurrence, reader, assessed, zero))
    if getattr(args, "include_restart", False) or getattr(args, "include_spatial", False) or hold:
        include_restart(r)
    if getattr(args, "include_spatial", False) or hold:
        include_diagnostic(r, SPATIAL_OWNER, SPATIAL_RELEASE, {"residual1": 1},
                           "0.64 / one-update density residual",
                           "One constant-pressure update on the original fine grid to locate the mass residual.")
    args.previous = args.previous.resolve(strict=True)
    destination = args.out.absolute()
    require(destination.parent == BOOK and destination == destination.resolve() and not destination.exists(),
            "use a fresh output directory directly under per-machine")
    prior, _ = r.previous(args)
    if capture and "stage_candidate_capture" not in prior:
        require(args.previous_sha256 == STAGE_FINE_REVIEW, "first candidate-only account requires its published 43-charge predecessor")
    if fixed_cfl and "stage_fixed_cfl" not in prior:
        require(args.previous_sha256 == STAGE_CAPTURE_REVIEW, "first fixed-CFL account requires its published 44-charge predecessor")
    if rhs_location and "stage_rhs_location" not in prior:
        require(args.previous_sha256 == STAGE_FIXED_REVIEW, "first RHS location account requires its published 45-charge predecessor")
    if target_time and "stage_target_time_recovery" not in prior:
        require(args.previous_sha256 == STAGE_RHS_REVIEW, "first target time recovery account requires its published 46-charge predecessor")
    if sst and "stage_sst_term_replay" not in prior:
        require(args.previous_sha256 == STAGE_TARGET_TIME_REVIEW, "first SST account requires its published 47-charge predecessor")
    if sst_return and "stage_sst_return_recovery" not in prior:
        require(args.previous_sha256 == STAGE_SST_REVIEW, "first SST return recovery requires its published 48-charge predecessor")
    if sst_retry and "stage_sst_admission_retry" not in prior:
        require(args.previous_sha256 == STAGE_SST_RETURN_ZERO_REVIEW, "first SST admission retry requires the published zero booking")
    if pressure_pair and "stage_peak_pressure_pair" not in prior:
        require(args.previous_sha256 == STAGE_SST_RETRY_REVIEW, "first pressure pair requires the published 49-charge account")
    if fifth_gas and "stage_fifth_gas_row" not in prior:
        require(args.previous_sha256 == STAGE_PRESSURE_REVIEW and
                prior["stage_peak_pressure_pair"]["settlement"]["sha256"] == STAGE_PRESSURE_SETTLEMENT,
                "first fifth-update gas account requires the published 50-charge pressure review")
    if gas_stream and "stage_gas_stream" not in prior:
        require(args.previous_sha256 == STAGE_FIFTH_GAS_REVIEW and
                prior["stage_fifth_gas_row"]["settlement"]["sha256"] == STAGE_FIFTH_GAS_SETTLEMENT and
                prior["stage_fifth_gas_row"]["status"] == "charged_without_native_comparison",
                "first separate-stream account requires the published 51-charge startup refusal")
    if warm21 and "stage_warm21" not in prior:
        require(args.previous_sha256 == STAGE_GAS_STREAM_REVIEW and
                prior["stage_gas_stream"]["settlement"]["sha256"] == STAGE_GAS_STREAM_SETTLEMENT,
                "first U201 warm-restart account requires the published 52-charge predecessor")
    if half_cap and "stage_half_cap" not in prior:
        stock = prior.get("stage_warm21", {})
        require(args.previous_sha256 == STAGE_WARM21_REVIEW and stock.get("status") == "measured_observation"
                and stock["settlement"]["sha256"] == STAGE_WARM21_SETTLEMENT
                and stock["assessment"]["sha256"] == STAGE_WARM21_ASSESSMENT,
                "first half-cap account requires the published 53-charge measured warm restart")
    if u202 and "stage_u202_row" not in prior:
        previous = prior.get("stage_half_cap", {})
        require(args.previous_sha256 == STAGE_HALF_CAP_REVIEW and previous.get("status") == "measured_observation"
                and previous["settlement"]["sha256"] == STAGE_HALF_CAP_SETTLEMENT
                and previous["assessment"]["sha256"] == STAGE_HALF_CAP_ASSESSMENT,
                "first U202 account requires the published 54-charge half-cap predecessor")
    if u202_box and "stage_u202_box" not in prior:
        previous = prior.get("stage_u202_row", {})
        require(args.previous_sha256 == STAGE_U202_REVIEW
                and previous["settlement"]["sha256"] == STAGE_U202_SETTLEMENT
                and previous["assessment"]["sha256"] == STAGE_U202_ASSESSMENT,
                "first bounded U202 account requires the published 55-charge predecessor")
    if common_pressure and "rotor_common_pressure" not in prior:
        previous = prior.get("stage_u202_box", {})
        previous_inventory = r.readref(prior["inventory"])
        require(args.previous_sha256 == STAGE_U202_BOX_REVIEW and previous_inventory["paid_count"] == 56
                and not previous_inventory["open_reservations"] and previous.get("run_id") == STAGE_U202_BOX_RUN
                and previous.get("grant", {}).get("sha256") == STAGE_U202_BOX_GRANT
                and previous.get("settlement", {}).get("sha256") == STAGE_U202_BOX_SETTLEMENT
                and previous.get("assessment", {}).get("sha256") == STAGE_U202_BOX_ASSESSMENT,
                "first Rotor common-pressure account requires the published 56-charge Stage close")
    if protected_pressure and "rotor_protected_pressure" not in prior:
        previous = prior.get("rotor_common_pressure", {})
        previous_inventory = r.readref(prior["inventory"])
        require(args.previous_sha256 == ROTOR_COMMON_REVIEW and previous_inventory["paid_count"] == 57
                and not previous_inventory["open_reservations"] and previous.get("run_id") == ROTOR_COMMON_RUN
                and previous.get("grant", {}).get("sha256") == ROTOR_COMMON_GRANT
                and previous.get("settlement", {}).get("sha256") == ROTOR_COMMON_SETTLEMENT
                and previous.get("assessment", {}).get("sha256") == ROTOR_COMMON_ASSESSMENT,
                "the protected Rotor pressure account requires the separately published 57-charge predecessor")
    if rank_file_pressure and "rotor_rank_file_pressure" not in prior:
        previous = prior.get("rotor_protected_pressure", {})
        previous_inventory = r.readref(prior["inventory"])
        require(args.previous_sha256 == ROTOR_PROTECTED_REVIEW and previous_inventory["paid_count"] == 58
                and not previous_inventory["open_reservations"] and previous.get("run_id") == ROTOR_PROTECTED_RUN
                and previous.get("grant", {}).get("sha256") == ROTOR_PROTECTED_GRANT
                and previous.get("settlement", {}).get("sha256") == ROTOR_PROTECTED_SETTLEMENT
                and previous.get("assessment", {}).get("sha256") == ROTOR_PROTECTED_ASSESSMENT,
                "the per-rank Rotor pressure account requires the published 58-charge predecessor")
    included = []
    for key, occurrence, reader, assessed, zero in accounts:
        previous = prior.get(key, {})
        for field, current in (("assessment", assessed), ("reservation_settlement", zero)):
            if field in previous:
                previous_pin = previous[field]["sha256"]
                require(current in (None, previous_pin), f"previously reviewed {key} receipt changed")
                if field == "assessment":
                    assessed = previous_pin
                else:
                    zero = previous_pin
        require(not (assessed and zero), "assessed and no-create claims conflict")
        evidence = {}
        context = reader(r, assessed, evidence)
        if zero:
            evidence.update(verify_no_create(r, context, zero))
        elif key in RESERVATION_ACCOUNTS and not (context[2] / "financial-close/settled.json").is_file():
            require(not assessed, "physics requires independent settlement")
            # The historical reconciler independently reads the signed reservation in its normal inventory below.
            evidence.update(status="reservation_held", max_vm_seconds=context[3]["max_vm_seconds"],
                            reservation_id=context[3]["reservation_id"], formal_score=None)
        else:
            require((context[2] / "financial-close/settled.json").is_file(),
                    f"the {key} reservation still requires independent settlement")
        included.append((key, occurrence or context[2].name, assessed, zero, evidence))
    pages = {name: (args.previous.parent / name).read_bytes() for name in r.PAGES.values()}
    with tempfile.TemporaryDirectory(dir=BOOK) as folder:
        work = Path(folder)
        raw = work / "raw"
        report = r.stage(SimpleNamespace(**(vars(args) | {"out": raw})))
        inventory = r.readref(report["inventory"])
        for key, occurrence, assessed, zero, evidence in included:
            paid = [x for x in inventory["subsequent_charges"] if x["occurrence_id"] == occurrence]
            held = [x for x in inventory["open_reservations"] if x["occurrence_id"] == occurrence]
            if evidence.get("status") == "reservation_held":
                require(key in RESERVATION_ACCOUNTS, "unexpected active scientific account")
                verify_fine_hold(evidence, held, paid, machine="rotor-37" if key in ROTOR_PRESSURE_ACCOUNTS else "stage-35")
            elif held:
                raise ValueError(f"the {key} reservation still requires independent settlement")
            elif paid:
                require(len(paid) == 1 and not zero and "status" in evidence and paid[0]["accepted_slot"] is None,
                        f"conflicting {key} charge or scientific status")
            else:
                require(zero and not assessed and evidence["status"] == "no_create",
                        "a no-create outcome requires its independent reservation receipt")
            if (key == "stage_u202_box" or key in ROTOR_PRESSURE_ACCOUNTS) and paid:
                old_inventory = r.readref(prior["inventory"])
                if all(row["occurrence_id"] != occurrence for row in old_inventory["subsequent_charges"]):
                    verify_appended_charge(old_inventory, inventory, occurrence)
            report[key] = evidence
        fine = r.doc(FINE, FINE_SHA)
        require(report["accepted_stage35_cases"] == 6 and
                inventory["fine_handback"]["sha256"] == fine["acceptance_sha256"], "different ordinary edition")
        five = r.doc(FIVE, FIVE_SHA)
        outcomes = stage35_outcomes(five, fine, r.readref(inventory["fine_handback"]))
        predecessor = pages["milestones.toml"].decode()
        merged = annotated((raw / "milestones.toml").read_text(), predecessor, outcomes)
        merged, report["m10_rows"] = preserve_benchmark_rows(merged, predecessor)
        output = work / "merged"
        output.mkdir()
        files = r.ordinary.render({"milestones.toml": merged.encode()}, pages, output)
        for name, data in files.items():
            (output / name).write_bytes(data)
        report["stage35_interface_checks"] = {"sources": [r.ref(FIVE), r.ref(FINE)],
                                               "limits": STATION_LIMITS, "momentum_limits": MOMENTUM_LIMITS,
                                               "returned": len(outcomes),
                                               "passed_all": sum(row["passed_all"] for row in outcomes.values()),
                                               "passed_both": sum(row["passed_both"] for row in outcomes.values())}
        if u202_box:
            require(report["stage35_interface_checks"] == prior["stage35_interface_checks"],
                    "diagnostic expense changed the six existing station results")
        report["outputs"] = {key: r.sha(output / name) for key, name in r.PAGES.items()}
        (output / "review.json").write_bytes(r.serialized(report))
        with (BOOK / "publish.lock").open("rb") as lock:
            r.fcntl.flock(lock, r.fcntl.LOCK_EX)
            require(not destination.exists() and all(r.sha(r.OG / k) == v for k, v in prior["outputs"].items()),
                    "published files or output directory changed since the selected review")
            os.rename(output, destination)
    return r.ref(destination / "review.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--previous-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--close", action="append", default=[])
    parser.add_argument("--include-restart", action="store_true",
                        help="Include the issued Rotor 37 fine-grid one-update diagnostic account")
    parser.add_argument("--include-spatial", action="store_true",
                        help="Include both the earlier restart account and its one-update density diagnostic")
    parser.add_argument("--include-pressure-hold", action="store_true",
                        help="Include the independently closed Rotor 37 pressure-hold account and its predecessors")
    parser.add_argument("--pressure-hold-result-sha256",
                        help="SHA-256 of the coordinator's post-settlement pressure-hold scientific-result.json")
    parser.add_argument("--pressure-hold-no-create-sha256",
                        help="Independently verified reservation-book settlement SHA-256 for a zero-create denial")
    parser.add_argument("--include-contact-pair", action="store_true",
                        help="Include the independently closed Rotor 37 whole-grid contact comparison and earlier accounts")
    parser.add_argument("--contact-pair-result-sha256",
                        help="SHA-256 of the post-settlement whole-grid contact scientific-result.json")
    parser.add_argument("--contact-pair-no-create-sha256",
                        help="Independently verified zero-create reservation settlement for the contact pair")
    parser.add_argument("--include-shared-state", action="store_true",
                        help="Include Rotor 37's independently closed three-role second correction and its predecessors")
    parser.add_argument("--shared-state-result-sha256", help="SHA-256 of the post-settlement three-role scientific-result.json")
    parser.add_argument("--shared-state-no-create-sha256", help="Independent zero-create reservation settlement SHA-256")
    parser.add_argument("--include-stage-mature-limiter", action="store_true",
                        help="Include Stage 35's independently settled mature-peak diagnostic and its predecessors")
    parser.add_argument("--stage-mature-limiter-result-sha256", help="SHA-256 of the post-settlement Stage 35 scientific-result.json")
    parser.add_argument("--stage-mature-limiter-no-create-sha256", help="Independent zero-create reservation settlement SHA-256")
    parser.add_argument("--include-stage-platform-retry", action="store_true",
                        help="Include the independently settled Stage 35 startup repair and the original paid attempt")
    parser.add_argument("--stage-platform-retry-result-sha256", help="SHA-256 of the startup repair's post-settlement scientific result")
    parser.add_argument("--stage-platform-retry-no-create-sha256", help="Independent zero-create settlement SHA-256 for the startup repair")
    parser.add_argument("--include-stage-runtime-repair", action="store_true",
                        help="Include the settled Stage 35 mature-peak MPI runtime repair and earlier accounts")
    parser.add_argument("--stage-runtime-repair-result-sha256", help="Reviewed eight-update physical assessment SHA-256")
    parser.add_argument("--stage-runtime-repair-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-fine-limiter", action="store_true",
                        help="Include the fine peak eight-update limiter reservation or independently closed charge")
    parser.add_argument("--stage-fine-limiter-result-sha256", help="SHA-256 of the fine post-settlement science result")
    parser.add_argument("--stage-fine-limiter-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-candidate-capture", action="store_true",
                        help="Include the signed fine-grid candidate-only account and all prior charges")
    parser.add_argument("--stage-candidate-capture-result-sha256", help="SHA-256 of the post-close owner assessment")
    parser.add_argument("--stage-candidate-capture-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-fixed-cfl", action="store_true",
                        help="Include the single fixed-CFL fine peak diagnostic and its signed predecessors")
    parser.add_argument("--stage-fixed-cfl-result-sha256", help="SHA-256 of the post-close fixed-CFL assessment")
    parser.add_argument("--stage-fixed-cfl-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-rhs-location", action="store_true",
                        help="Include the fine native RHS diagnostic reservation or closed charge together with its signed predecessors")
    parser.add_argument("--stage-rhs-location-result-sha256", help="SHA-256 of the independently assessed native or technical outcome")
    parser.add_argument("--stage-rhs-location-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-target-time-recovery", action="store_true",
                        help="Include the single fine Stage 35 target time recovery account and its signed predecessors")
    parser.add_argument("--stage-target-time-recovery-result-sha256", help="SHA-256 of the post-close native or technical assessment")
    parser.add_argument("--stage-target-time-recovery-no-create-sha256", help="Independent zero-create settlement SHA-256")
    parser.add_argument("--include-stage-sst-term-replay", action="store_true",
                        help="Join the two-site SST diagnostic reservation or charge to the signed Stage 35 campaign")
    parser.add_argument("--stage-sst-term-replay-result-sha256", help="Digest of the independent post-close science assessment")
    parser.add_argument("--stage-sst-term-replay-no-create-sha256", help="Digest of the independent zero-create settlement")
    parser.add_argument("--include-stage-sst-return-recovery", action="store_true",
                        help="Join the fine Stage 35 SST target return diagnostic and its signed predecessors")
    parser.add_argument("--stage-sst-return-recovery-result-sha256", help="Digest of the post-close assessment")
    parser.add_argument("--stage-sst-return-recovery-no-create-sha256", help="Digest of the independent zero-create settlement")
    parser.add_argument("--include-stage-sst-admission-retry", action="store_true",
                        help="Join the separate second admission for the same Stage 35 SST diagnostic")
    parser.add_argument("--stage-sst-admission-retry-result-sha256", help="Digest of the post-close assessment")
    parser.add_argument("--stage-sst-admission-retry-no-create-sha256", help="Digest of the independent zero-create settlement")
    parser.add_argument("--include-stage-peak-pressure-pair", action="store_true",
                        help="Join the matched coarse Stage 35 outlet-pressure diagnostic and its predecessors")
    parser.add_argument("--stage-peak-pressure-pair-result-sha256", help="Digest of the post-close assessment")
    parser.add_argument("--stage-peak-pressure-pair-no-create-sha256", help="Digest of the independent zero-create settlement")
    parser.add_argument("--include-stage-fifth-gas-row", action="store_true",
                        help="Join the fine Stage 35 fifth gas update and its settled pressure predecessor")
    parser.add_argument("--stage-fifth-gas-row-result-sha256", help="Digest of the post-close assessment")
    parser.add_argument("--stage-fifth-gas-row-no-create-sha256", help="Digest of the independent zero-create settlement")
    parser.add_argument("--include-stage-gas-stream", action="store_true",
                        help="Join the separate-stream fine gas diagnostic and its closed predecessor")
    parser.add_argument("--stage-gas-stream-result-sha256", help="Digest of the post-close assessment")
    parser.add_argument("--stage-gas-stream-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--include-stage-warm21", action="store_true",
                        help="Join the fine Stage 35 U201 warm continuation and its paid predecessors")
    parser.add_argument("--stage-warm21-result-sha256", help="Digest of the independent post-close assessment")
    parser.add_argument("--stage-warm21-no-create-sha256", help="Digest of the zero-create reservation settlement")
    parser.add_argument("--include-stage-half-cap", action="store_true",
                        help="Join the single fine half-cap gas update comparison and its warm stock predecessor")
    parser.add_argument("--stage-half-cap-result-sha256", help="Digest of the independent post-close assessment")
    parser.add_argument("--stage-half-cap-no-create-sha256", help="Digest of the zero-create reservation settlement")
    parser.add_argument("--include-stage-u202-row", action="store_true",
                        help="Join the fine Stage 35 U201 to U202 gas-row diagnostic and its paid predecessors")
    parser.add_argument("--stage-u202-row-result-sha256", help="Digest of the independent post-close assessment")
    parser.add_argument("--stage-u202-row-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--include-stage-u202-box", action="store_true",
                        help="Join the separately issued U202 bounded preflight return and its predecessors")
    parser.add_argument("--stage-u202-box-result-sha256", help="Digest of the independent post-close assessment")
    parser.add_argument("--stage-u202-box-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--include-rotor-common-pressure", action="store_true",
                        help="Join the Rotor 37 fine shared-pressure trajectory and its separately closed Stage predecessor")
    parser.add_argument("--rotor-common-pressure-result-sha256", help="Digest of the independently read branch assessment")
    parser.add_argument("--rotor-common-pressure-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--include-rotor-protected-pressure", action="store_true",
                        help="Join the independently issued Rotor 37 protected pressure study after its first occurrence")
    parser.add_argument("--rotor-protected-pressure-result-sha256", help="Digest of the protected pressure assessment")
    parser.add_argument("--rotor-protected-pressure-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--include-rotor-rank-file-pressure", action="store_true",
                        help="Join the Rotor 37 pressure study with per-rank startup evidence")
    parser.add_argument("--rotor-rank-file-pressure-result-sha256", help="Digest of its scientific assessment")
    parser.add_argument("--rotor-rank-file-pressure-no-create-sha256", help="Digest of an independent zero-create settlement")
    parser.add_argument("--fine-handback", type=Path)
    parser.add_argument("--fine-handback-sha256")
    print(json.dumps(stage(parser.parse_args()), indent=2))
