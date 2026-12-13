"""Rebuild the API snapshot used by the tests.

The values below were copied from the live BODC metadata API
(https://api.linked-systems.uk/api/meta/v2/) on 2026-12-09, trimmed to the
fields the harvester reads. Contact names and e-mail addresses are left out
on purpose: the index never stores them.

Run:  python tests/fixtures/build_fixtures.py
"""

import json
from pathlib import Path

HERE = Path(__file__).parent

LABELS = {
    "ADEPZZ01": "Depth (spatial coordinate) relative to water surface in the water body",
    "ALATZZ01": "Latitude north",
    "ALONZZ01": "Longitude east",
    "PTCHEI01": "Orientation (pitch) of measurement platform by inclinometer",
    "ELTMEP01": "Elapsed time relative to 1970-01-01T00:00:00Z",
    "CNDCST01": "Electrical conductivity of the water body by CTD",
    "TEMPST01": "Temperature of the water body by CTD or STD",
    "PRESPR01": "Pressure (spatial coordinate) exerted by the water body by profiling pressure sensor and correction to read zero at sea level",
    "PSALST01": "Practical salinity of the water body by CTD and computation using UNESCO 1983 algorithm",
    "SIGTEQST": "Sigma-T of the water body by computation from salinity and temperature using UNESCO algorithm",
    "CPHLPR01": "Concentration of chlorophyll-a {chl-a CAS 479-61-8} per unit volume of the water body [particulate >unknown phase] by in-situ chlorophyll fluorometer",
    "CCOMD002": "Concentration of coloured dissolved organic matter {CDOM Gelbstoff} per unit volume of the water body [dissolved plus reactive particulate phase] by in-situ WET Labs FDOM ECO fluorometer",
    "BVSFO700": "Volume scattering coefficient of electromagnetic radiation (700nm wavelength) {Beta} in the water body by in-situ optical backscatter measurement",
    "BVSFO532": "Volume scattering coefficient of electromagnetic radiation (532nm wavelength) {Beta} in the water body by in-situ optical backscatter measurement",
    "FCNTRW01": "Raw signal (counts) of instrument output by in-situ chlorophyll fluorometer",
    "FCNTCDOM": "Raw signal (counts) of instrument output by linear-response CDOM fluorometer",
    "DOXYAAOP": "Concentration of oxygen {O2 CAS 7782-44-7} per unit volume of the water body [dissolved plus reactive particulate phase] by optode",
    "OXYSOP01": "Saturation of oxygen {O2 CAS 7782-44-7} in the water body [dissolved plus reactive particulate phase] by in-situ oxygen optode and computation from concentration",
    "NTLOCF01": "Concentration of nitrate+nitrite {NO3+NO2} per unit volume of the water body [dissolved plus reactive particulate <0.4/0.45um phase] by in-situ nutrient analysis system and colorimetry",
    "NITMPR01": "Temperature of nitrate (+nitrite) determination",
    "DWIRRXUD": "Downwelling vector irradiance as energy of electromagnetic radiation (PAR wavelengths) in the water body by cosine-collector radiometer",
}

# Sensor packages, as (model, maker, model_name, instrument_type, [(p01, og1, unit)]).
NAV_SLOCUM = ("Teledyne Webb Research Slocum G1+G2 Glider Navigation data logger", "Teledyne Webb Research",
              "Slocum G1+G2 Glider Navigation data logger", "data loggers",
              [("ADEPZZ01", "GLIDER_DEPTH", "m"), ("PTCHEI01", "GLIDER_PITCH", "deg"),
               ("ALATZZ01", "LATITUDE", "degree_north"), ("ALONZZ01", "LONGITUDE", "degree_east")])
NAV_G3S = ("Teledyne Webb Research Slocum G3S Glider Navigation data logger", "Teledyne Webb Research",
           "Teledyne Webb Research Slocum G3S Glider Navigation data logger", "data loggers", NAV_SLOCUM[4])
NAV_SG = ("Kongsberg Seaglider M1 Glider data logger", "Kongsberg Maritime", "Seaglider M1 Glider data logger",
          "data loggers", NAV_SLOCUM[4])
GPCTD = ("Sea-Bird Slocum Glider Payload {GPCTD} CTD", "Sea-Bird Scientific", "SBE Slocum Glider Payload (GPCTD) CTD",
         "water temperature sensor",
         [("CNDCST01", "CNDC", "S/m"), ("PRESPR01", "PRES", "decibar"), ("TEMPST01", "TEMP", "degree_Celsius"),
          ("ELTMEP01", "TIME", "s")])
CTSAIL = ("Sea-Bird CT Sail CTD", "Sea-Bird Scientific", "Sea-Bird Scientific Unpumped CT sail CTD",
          "water temperature sensor",
          GPCTD[4] + [("SIGTEQST", "SIGMA_T", "kg/m^3"), ("PSALST01", "PSAL", "psu")])
LEGATO = ("RBR Legato3 CTD", "RBR", "RBR Legato3 CTD", "CTD",
          [("CNDCST01", "CNDC", "S/m"), ("PRESPR01", "PRES", "decibar"), ("TEMPST01", "TEMP", "degree_Celsius"),
           ("PSALST01", "PSAL", "psu")])
FLBBCD = ("WET Labs {Sea-Bird WETLabs} ECO Puck Triplet FLBBCD-SLC scattering fluorescence sensor", "WET Labs",
          "WETLabs ECO Puck Triplet FLBBCD-SLC scattering fluorescence sensor", "radiometers",
          [("CPHLPR01", "CHLA", "mg/m3"), ("CCOMD002", "CDOM", "ppb"), ("BVSFO700", "BETA_BACKSCATTERING700", "m-1.sr-1")])
BB2FL = ("WET Labs {Sea-Bird WETLabs} ECO Puck Triplet BB2FL-SLC {FLBBBB-SLC} scattering fluorescence sensor", "WET Labs",
         "WETLabs ECO Puck Triplet BB2FL-SLC scattering fluorescence sensor", "radiometers",
         [("CPHLPR01", "CHLA", "mg/m3"), ("BVSFO532", "BETA_BACKSCATTERING532", "m-1.sr-1"),
          ("BVSFO700", "BETA_BACKSCATTERING700", "m-1.sr-1")])
BBFL2 = ("WET Labs {Sea-Bird WETLabs} ECO Puck Triplet BBFL2-IRB scattering fluorescence sensor", "WET Labs",
         "WETLabs ECO Puck Triplet BBFL2-IRB scattering fluorescence sensor", "radiometers",
         [("FCNTRW01", "FLUORESCENCE_CHLA", "count"), ("FCNTCDOM", "FLUORESCENCE_CDOM", "count")])
OPTODE = ("Aanderaa 4831 oxygen optode", "Aanderaa", "Oxygen optode 4831", "dissolved gas sensors",
          [("OXYSOP01", "OXYSAT_DOXY", "%"), ("DOXYAAOP", "MOLAR_DOXY", "micromole/l")])
NITRATE_LOC = ("National Oceanography Centre (NOC) Nitrate and Nitrite v5 Lab-On-Chip (LOC) sensor",
               "National Oceanography Centre",
               "National Oceanography Centre (NOC) Nitrate and Nitrite v5 Lab-On-Chip (LOC) sensor", "nutrient analysers",
               [("ELTMEP01", "TIME", "s"), ("NTLOCF01", "NITRATE_NITRITE", "umol/l"), ("NITMPR01", "TEMP_NITR", "degC")])
QSP = ("Biospherical Instruments QSP-2150 underwater PAR sensor", "Biospherical Instruments",
       "Biospherical Instruments QSP-2150 underwater PAR sensor", "radiometers",
       [("DWIRRXUD", "DOWNWELLING_PAR", "microMoleQuanta/m^2/sec")])
ALR_NAV = ("National Oceanography Centre (NOC) Autosub Long Range {ALR} v2 data logger", "National Oceanography Centre",
           "Autosub Long Range v2 {ALR} data logger", "data loggers", [])
SBE52 = ("Sea-Bird SBE 52-MP moored profiler CTD", "Sea-Bird Scientific", "Sea-Bird SBE 52-MP moored profiler CTD", "CTD",
         [("CNDCST01", "CNDC", "S/m"), ("TEMPST01", "TEMP", "degree_Celsius")])

SLOCUM_G2 = ("Teledyne Webb Research Slocum G2 glider", "Teledyne Webb Research", "slocum", "G2")
SLOCUM_G3S = ("Teledyne Webb Research Slocum G3S glider", "Teledyne Webb Research", "slocum",
              "Teledyne Webb Research Slocum G3S glider")
SEAGLIDER = ("Seaglider M1 glider", "Kongsberg Maritime", "seaglider", "M1")
ALR = ("Autosub Long Range 1500", "National Oceanography Centre", "Autosub Long Range", "Autosub Long Range 1500")

# deployment id -> (start-date as the API spells it, platform model, (serial, name, family), sensors)
# The start-date field really does come back in two formats.
INFO = {
    "553": (20210214, SLOCUM_G2, ("unit_405", "Doombar", "open ocean glider"), [NAV_SLOCUM, FLBBCD, GPCTD]),
    "554": (20210215, SLOCUM_G2, ("unit_439", "HSB", "open ocean glider"), [NAV_SLOCUM, FLBBCD, GPCTD]),
    "755": (20261006, SLOCUM_G3S, ("unit_1202", "Unit_1202", "open ocean glider"),
            [OPTODE, GPCTD, FLBBCD, NAV_G3S, NITRATE_LOC]),
    "537": (20190513, ALR, ("ALR_4", "ALR_4", "open ocean glider"), [ALR_NAV, SBE52]),
    "368": (20160702, SEAGLIDER, ("sg532", "Bellatrix", "open ocean glider"), [BBFL2, OPTODE, NAV_SG, CTSAIL]),
    "374": (20170210, SEAGLIDER, ("sg605", "Bowmore", "open ocean glider"), [BBFL2, NAV_SG, OPTODE, CTSAIL]),
    "644": ("07-MAR-24", SLOCUM_G3S, ("unit_1068", "Unit_1068", "open ocean glider"), [FLBBCD, LEGATO, NAV_G3S]),
    "631": (20240419, SLOCUM_G2, ("unit_544", "Royal_Navy_unit_544", "coastal glider"), [GPCTD, FLBBCD, NAV_SLOCUM]),
    "708": (20251028, SLOCUM_G2, ("unit_305", "Dolomite", "coastal glider"), [GPCTD, NAV_SLOCUM]),
    "615": (20230807, SLOCUM_G2, ("unit_331", "Coprolite", "coastal glider"), [NAV_SLOCUM, GPCTD, BB2FL]),
    "698": ("10-AUG-25", SEAGLIDER, ("sg673", "Bottlenose", "open ocean glider"), [CTSAIL, OPTODE, BBFL2, QSP, NAV_SG]),
}

# Sensor serial numbers as the API returns them (SENSORINSTANCE.SENSOR_SERIAL_NO), in the same order as
# each deployment's sensors above. None = not captured from the live API, so left out rather than guessed.
SERIALS = {
    "368": ["1168", "286", "sg532", "0226"],
    "374": ["1166", "sg605", None, "217"],
    "537": ["ALR_4", "0177"],
    "553": ["unit_405", "3408", "9141"],
    "554": ["unit_439", "3354", "9144"],
    "615": ["unit_331", "9105", "1609"],
    "631": ["9255", "3982", "unit_544"],
}

# campaign summaries copied verbatim from inventory/campaigns
CAMPAIGNS = [
    dict(campaignCode=427, shortProjectName="A-68 Iceberg Experiment", campaignName="A-68 Iceberg Experiment",
         summaryReport="This campaign involved the deployment of two slocum gliders in the Southern Ocean to investigate Iceberg A-68 and the impact on the surrounding water column. The campaign is funded by the UK Government Blue Belt Programme, the Government of South Georgia and the South Sandwich Islands and the Natural Environment Research Council (NERC). The gliders were deployed in February 2021 from RRS James Cook (JR211).",
         campaignStartDate="2021-02-01", campaignEndDate="2021-05-06",
         deployments=[
             dict(deploymentCode="553", platformDescription="Doombar", deploymentStartDate="2021-02-14 14:39:00",
                  deploymentPlannedStartDate="2021-02-01 00:00:00", deploymentEndDate="2021-05-06 15:13:00",
                  deploymentPlannedEndDate="2021-05-31 00:00:00", activeDeployment="0"),
             dict(deploymentCode="554", platformDescription="HSB", deploymentStartDate="2021-02-15 19:05:00",
                  deploymentPlannedStartDate="2021-02-01 00:00:00", deploymentPlannedEndDate="2021-05-31 00:00:00",
                  activeDeployment="0")]),
    dict(campaignCode=604, shortProjectName="AASI", campaignName="AASI Science Trials",
         summaryReport="This campaign involves the deployment of 4 Slocum gliders and 1 Seaglider in Nice, France as part of the Future Marine Research Infrastructures (FMRI) Accelerating Adoption of Sensor Innovation (AASI) programme, funded by NERC. Units 886 and 1202 were equipped with the NOC nutrient LoC sensor developed under the ASIMOV project.",
         campaignStartDate="2026-10-05", campaignEndDate="2026-10-30",
         deployments=[
             dict(deploymentCode="755", platformDescription="Unit_1202", deploymentStartDate="2026-10-06 09:15:00",
                  deploymentPlannedStartDate="2026-10-05 00:00:00", deploymentEndDate="2026-10-22 09:45:51",
                  deploymentPlannedEndDate="2026-10-30 00:00:00", activeDeployment="0")]),
    dict(campaignCode=402, shortProjectName="Oceanids", campaignName="ALR Loch Ness May 2019",
         summaryReport="Trial ALR deployment May 2019",
         campaignStartDate="2019-05-13", campaignEndDate="2019-07-12",
         deployments=[
             dict(deploymentCode="537", platformDescription="ALR_4", deploymentStartDate="2019-05-13 15:00:00",
                  deploymentEndDate="2019-07-12 00:00:00", activeDeployment="0")]),
    dict(campaignCode=289, shortProjectName="BoBBLE", campaignName="BoBBLE",
         summaryReport="This campaign involved the deployment of six seagliders in the southern Bay of Bengal as part of the NERC funded Bay of Bengal Boundary Layer Experiment. The gliders were deployed between June and July 2016 from the ORV Sindhu Sadhana to take measurements along a 400 km section at 8°N, between 85 and 90°E.",
         campaignStartDate="2016-06-14", campaignEndDate="2016-07-28",
         deployments=[
             dict(deploymentCode="368", platformDescription="Bellatrix", deploymentStartDate="2016-07-02 04:56:00",
                  deploymentEndDate="2016-07-16 05:22:00", activeDeployment="0")]),
    dict(campaignCode=299, shortProjectName="EEL", campaignName="EEL 6",
         summaryReport="This campaign involved the deployment of one seaglider, in the North East Atlantic as part of the NERC-funded, long term monitoring programme the Extended Ellett Line. The glider was deployed in February 2017 from Vessel Schiehallion and recovered by the RRS Discovery in August 2017.",
         campaignStartDate="2017-02-09", campaignEndDate="2017-05-26",
         deployments=[
             dict(deploymentCode="374", platformDescription="Bowmore", deploymentStartDate="2017-02-10 14:10:00",
                  deploymentEndDate="2017-05-26 00:00:00", activeDeployment="0")]),
    dict(campaignCode=518, shortProjectName="HECLA 3", campaignName="HECLA 3",
         summaryReport="This campaign involved the deployment of eight slocum gliders in the North Sea as part of the HECLA 3 project  funded by the Defence Science and Technology Laboratory. Gliders were deployed between April and May 2024 and recovered between April and June 2024.",
         campaignStartDate="2024-03-07", campaignEndDate="2024-06-09",
         deployments=[
             dict(deploymentCode="644", platformDescription="Unit_1068",
                  deploymentPlannedStartDate="2024-03-07 00:00:00", deploymentPlannedEndDate="2024-05-31 00:00:00"),
             dict(deploymentCode="631", platformDescription="Royal_Navy_unit_544",
                  deploymentStartDate="2024-04-19 11:20:00", deploymentPlannedStartDate="2024-03-07 00:00:00",
                  deploymentEndDate="2024-05-21 05:00:00", deploymentPlannedEndDate="2024-05-31 00:00:00",
                  activeDeployment="0")]),
    dict(campaignCode=574, shortProjectName="MOGli", campaignName="MOGli 14 - Met Office Winter 2025",
         summaryReport="This campaign involved the deployment of two slocum gliders in the North Sea near the JONSIS line East of Orkney, funded by the UK Met Office. The first glider was deployed in October 2025. The glider Unit_305 was recovered early in March 2026 due to a water leak and the spare Unit_405 was deployed until its recovery in April 2026.\n",
         campaignStartDate="2025-10-27", campaignEndDate="2026-06-01",
         deployments=[
             dict(deploymentCode="708", platformDescription="Dolomite", deploymentStartDate="2025-10-28 10:20:33",
                  deploymentPlannedStartDate="2025-10-27 00:00:00", deploymentEndDate="2026-03-06 12:28:00",
                  deploymentPlannedEndDate="2026-06-01 00:00:00", activeDeployment="0")]),
    dict(campaignCode=500, shortProjectName="MOGli", campaignName="MOGli 4 - Met Office August 2023",
         summaryReport="This campaign involved the deployment of one slocum glider, Cabot, in the North Sea near the JONSIS line East of Orkney in November 2023 funded by the UK Met Office. The glider was recovered in March 2024.",
         campaignStartDate="2023-08-01", campaignEndDate="2023-10-23",
         deployments=[
             dict(deploymentCode="615", platformDescription="Coprolite", deploymentStartDate="2023-08-07 15:00:00",
                  deploymentPlannedStartDate="2023-08-01 00:00:00", deploymentPlannedEndDate="2023-11-01 00:00:00",
                  activeDeployment="0")]),
    dict(campaignCode=566, shortProjectName="eSWEETS", campaignName="eSWEETS3b",
         summaryReport="This campaign involved the deployment of two Slocum gliders and one Seaglider in the North Sea, funded under the Natural Environmental Research Council (NERC) Science Delivery directed research programme.",
         campaignStartDate="2025-08-10", campaignEndDate="2025-12-31",
         deployments=[
             dict(deploymentCode="698", platformDescription="Bottlenose",
                  deploymentPlannedStartDate="2025-08-10 00:00:00", deploymentPlannedEndDate="2025-12-31 00:00:00")]),
]


def info_doc(dep_id: str) -> dict:
    start, (ddesc, maker, ptype, model), (serial, code, family), sensors = INFO[dep_id]
    camp = next(c for c in CAMPAIGNS if any(d["deploymentCode"] == dep_id for d in c["deployments"]))
    return {"EGODeployment": [{
        "DEPLOYMENT_ID": int(dep_id),
        "DEPLOYMENT_START_DATE": start,
        "CAMPAIGNNAME": camp["campaignName"],
        "PROJNAME": camp["shortProjectName"],
        "PLATFORMMODEL": [{"DDESC": ddesc, "PLATFORM_MAKER": maker, "PLATFORM_TYPE": ptype, "MODEL_NAME": model}],
        "PLATFORMINSTANCE": [{"GLIDER_SERIAL_NO": serial, "PLATFORM_CODE": code, "PLATFORM_FAMILY": family}],
        "SENSORLIST": [{
            "SENSORMODEL": [{"SENSOR_MODEL": s[0], "SENSOR_MAKER": s[1], "MODEL_NAME": s[2], "INSTRUMENT_TYPE": s[3]}],
            "SENSORINSTANCE": [{"SENSOR_SERIAL_NO": serial}] if (serial := (SERIALS.get(dep_id) or [None] * 9)[i])
            else [],
            "PARAMETERLIST": [{
                "OBJECTTYPE": "parameter",
                "SDN_PARAMETER_URN": f"http://vocab.nerc.ac.uk/collection/P01/current/{p01}/",
                "PREFLABEL": LABELS[p01],
                "OG1_PARAMETER_URN": og1,
                "OG1_UOM_UM": unit,
            } for p01, og1, unit in s[4]],
        } for i, s in enumerate(sensors)],
    }]}


def main() -> None:
    (HERE / "info").mkdir(exist_ok=True)
    (HERE / "campaigns.json").write_text(json.dumps({"campaigns": CAMPAIGNS}, indent=1))
    for dep_id in INFO:
        (HERE / "info" / f"{dep_id}.json").write_text(json.dumps(info_doc(dep_id), indent=1))
    print(f"wrote {len(CAMPAIGNS)} campaigns, {len(INFO)} deployments")


if __name__ == "__main__":
    main()
