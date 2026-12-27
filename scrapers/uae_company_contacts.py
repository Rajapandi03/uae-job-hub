"""
uae_company_contacts.py - Verified UAE employer contact directory and live contact enricher.
Provides static lookup across verified UAE tech/AI companies and safe online enrichment
via company career/contact pages and DuckDuckGo search.
"""

import re
import unicodedata
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup

UAE_PHONE_RE = re.compile(
    r"(?:\+971|00971)[\s\-]?(?:\(0\))?[\s\-]?\d{1,2}[\s\-]?\d{3}[\s\-]?\d{3,4}"
    r"|\b0[423679][\s\-]?\d{3}[\s\-]?\d{4}\b"
    r"|\b05[024568][\s\-]?\d{3}[\s\-]?\d{4}\b"
    r"|\b(?:800|600)[\s\-]?\d{3,7}\b"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", re.I)
WA_LINK_RE = re.compile(r'https?://(?:wa\.me|api\.whatsapp\.com)/[^\s<>"\')]+', re.I)
NOISE_EMAIL_PREFIXES = (
    "abuse@", "_mb@", "noreply@", "no-reply@", "privacy@", "donotreply@",
    "mailer-daemon@", "postmaster@", "info@naukrigulf", "support@bayt",
    "sentry@", "example@", "wixpress", "schemas@",
)
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
PORTAL_DOMAINS = {
    "linkedin.com", "indeed.com", "ae.indeed.com", "bayt.com", "naukrigulf.com",
    "gulftalent.com", "glassdoor.com", "boards.greenhouse.io", "jobs.ashbyhq.com",
    "jobs.lever.co", "apply.workable.com", "jobs.smartrecruiters.com",
}

UAE_COMPANY_DIRECTORY = {'20five': {'addr': 'Dubai, UAE (20Five Regional Tech & AI Hub)',
            'email': 'hello@20five.co',
            'phone': '+971 58 200 5042'},
 'aarika': {'addr': 'Office 3802, Churchill Business Tower, Business Bay, Dubai, UAE',
            'email': 'Info@aarikarealestate.com',
            'phone': '+971 54 232 0369'},
 'abl electromechanical': {'addr': 'Al Quoz Industrial Area 3 / Business Bay Al Manara Towers, Dubai, UAE',
                           'email': 'career@abluae.com',
                           'phone': '+971 4 551 5620'},
 'adecco': {'addr': 'Marina Plaza (Middle East HQ), Dubai Marina Road, P.O. Box 103949, Dubai, UAE',
            'email': 'naheeda.kausar@adecco.com | AdeccoAE.Info@adecco.com | csc.me@adecco.com',
            'phone': '+971 4 368 7900'},
 'ai71': {'addr': 'Yas Creative Hub Tower 2 / Masdar City, Abu Dhabi, UAE (ATRC Venture)',
          'email': 'contact@ai71.ai | https://ai71.ai',
          'phone': '+971 2 699 2700 (Group Hub)'},
 'al ain business center': {'addr': 'Shop 13, Al Rigga Building, Baniyas Square, Deira, Dubai, UAE',
                            'email': 'help@alainbcenter.com',
                            'phone': '+971 4 323 6477 | Mob/WA: +971 50 843 7672'},
 'al otaiba': {'addr': '4th-5th Fl, Limra Business Centre, 824 Sultan Bin Zayed 1st St, Al Nahyan, Abu Dhabi',
               'email': 'https://www.alotaiba.com/',
               'phone': '+971 2 633 1333'},
 'algoquant': {'addr': 'Dubai (Quantitative Investment & AI Systems)',
               'email': 'https://www.aq.io',
               'phone': 'https://www.aq.io'},
 'anybotics': {'addr': 'UAE Partner (Sigma Enterprises LLC): Street 51, Dubai Investment Park 1, Dubai, UAE',
               'email': 'https://www.anybotics.com/contacts/ | https://www.sep.ae',
               'phone': '+971 4 817 8666 (UAE Partner) | +41 44 500 20 60 (HQ)'},
 'arada': {'addr': '19th Floor, Festival Tower, Dubai Festival City, Dubai (Sharjah/Aljada)',
           'email': 'discovery@arada.com | legal@arada.com',
           'phone': '+971 800 272 32'},
 'aspire manpower': {'addr': 'AUH: Office 1403, Tower A, Green Emirates Bldg, Electra St | DXB: Office 430C, '
                             'Ibn Battuta Gate',
                     'email': 'cv@aspirems.ae | info@aspirems.ae',
                     'phone': '+971 2 666 9097 (AUH) | +971 4 834 0181 (DXB)'},
 'bain': {'addr': 'Capital Plaza Office Tower, Level 21 Office 21-01, Corniche Rd, Abu Dhabi, UAE',
          'email': 'https://www.bain.com/careers/',
          'phone': '+971 2 236 6108'},
 'bidfood': {'addr': 'Plot No. 597-974, Dubai Investment Park 2, Dubai, UAE',
             'email': 'https://www.bidfoodme.com',
             'phone': 'https://www.bidfoodme.com'},
 'binance': {'addr': 'Abu Dhabi Global Market (ADGM), Al Maryah Island, Abu Dhabi, UAE',
             'email': 'https://www.binance.com/en/careers',
             'phone': 'https://www.binance.com/en/careers'},
 'birbal': {'addr': 'Al Zahiya, P.O. Box 131431, Abu Dhabi, UAE (Birbal AI LLC)',
            'email': 'https://birbalai.com/contact',
            'phone': 'https://birbalai.com/contact'},
 'brain co': {'addr': 'Abu Dhabi & Dubai Tech Hubs, UAE',
              'email': 'general@brain.co | info@cerebras.ai',
              'phone': 'https://jobs.ashbyhq.com/brain.co'},
 'brainlake': {'addr': 'Office 1803, Concord Tower, Dubai Media City, P.O. Box 184570, Dubai, UAE',
               'email': 'hello@brainlake.com',
               'phone': '+971 4 579 2288'},
 'brightway': {'addr': 'Musaffah 3, Store No. 327 (Near Old ADNOC), Abu Dhabi, UAE',
               'email': 'info@brightwayuae.com',
               'phone': '+971 2 6795522 | Mob: +971 55 370 2350 / +971 54 749 6880'},
 'bytedance': {'addr': 'Dubai Media City (Business Central Tower A) — BytePlus/CIS Team, Dubai',
               'email': 'https://jobs.bytedance.com/',
               'phone': 'https://jobs.bytedance.com/'},
 'bytespark': {'addr': 'Abu Dhabi AI Analytics Operations & DIFC Dubai',
               'email': 'info@bytespark.ai',
               'phone': 'https://bytespark.ai'},
 'canonical': {'addr': 'UAE / Global Distributed Remote (London HQ — Canonical Ubuntu)',
               'email': 'https://canonical.com/careers',
               'phone': 'https://canonical.com/careers'},
 'cargox': {'addr': 'Abu Dhabi MPCI Trade AI Integration (Remote / UAE)',
            'email': 'support@cargox.io',
            'phone': 'https://cargox.io'},
 'cerebras': {'addr': 'Abu Dhabi (G42 / Condor Galaxy Supercomputing AI Partnership)',
              'email': 'https://www.cerebras.ai/careers',
              'phone': '+971 2 699 2700 (G42 Abu Dhabi Partner)'},
 'cntxt': {'addr': 'Abu Dhabi Headquarters & IFZA Dubai Silicon Oasis, UAE (CNTXT FZCO)',
           'email': 'sales@cntxt.tech | support@klkt.ai',
           'phone': 'https://www.cntxt.tech'},
 'code chain': {'addr': 'UAE (Dubai Silicon Oasis / Abu Dhabi Client Delivery — Vizor AI)',
                'email': 'Via Bayt Portal',
                'phone': 'Via Bayt Direct Apply'},
 'convergint': {'addr': 'RAK: Al Hamra Ind. Zone SHA 05 & Khalifa Bin Zayed City #8 | DXB: Warehouse #4, 11 '
                        'B St, Al Quoz',
                'email': 'https://www.convergint.com',
                'phone': '+971 7 227 5957 (RAK) | +971 4 323 5651 (DXB)'},
 'core42': {'addr': 'Al Khatem Tower, ADGM Square, Al Maryah Island, Abu Dhabi, UAE (G42 Group)',
            'email': 'https://www.core42.ai | https://careers.g42.ai/',
            'phone': '+971 2 699 2700 (G42 Group) | +971 52 452 9133 (Presight/Group)'},
 'cpx': {'addr': '4th Floor, Z23, Mohamed Bin Zayed City, Abu Dhabi, UAE',
         'email': 'contactus@cpx.net',
         'phone': '+971 800 2255279 (800 CALLCPX)'},
 'crewlia': {'addr': 'Abu Dhabi / UAE Remote AI Labs & Research Operations',
             'email': 'support@micro1.ai',
             'phone': 'https://crewlia.in'},
 'cygnus': {'addr': 'Office 106, 1st Fl, Emaar Square Building 4, Downtown Dubai, UAE',
            'email': 'info@cygnus.co',
            'phone': '+971 4 435 6800'},
 'dalil': {'addr': 'Dubai, United Arab Emirates (Dalil Information Technology)',
           'email': 'recruitment@dalil.tech | a.ahamed@dalil.tech',
           'phone': 'Via Direct Recruitment Email / LinkedIn'},
 'datamatics': {'addr': 'Meydan Grandstand 6th Fl, Nad Al Sheba / Shatha Tower, Dubai Media City, Dubai',
                'email': 'business@datamatics.com',
                'phone': '+971 4 431 0172'},
 'delphi consulting': {'addr': '14th Fl, Suite 1407, Concord Tower, Dubai Media City, P.O. Box 451893, Dubai',
                       'email': 'info@delphime.com | info@delphixai.com',
                       'phone': '+971 4 320 0033'},
 'dicetek': {'addr': 'DXB: Office 307 New Century City Tower, Port Saeed | AUH: Al Wahda City Tower',
             'email': 'career@dicetekuae.com | ruksana@dicetekuae.com | info@dicetekuae.com',
             'phone': '+971 4 299 9002'},
 'digital workspaces': {'addr': 'Office M03, Al Tawhidi Building 1, Khalid Bin Al Waleed Rd, Bur Dubai, '
                                'Dubai, UAE',
                        'email': 'info@digiworkspaces.com',
                        'phone': '+971 4 353 9447 / +971 4 223 3670 | Mob: +971 54 484 2676'},
 'discovered': {'addr': 'UAE Executive AI Recruitment Partner (Abu Dhabi / Dubai Placements)',
                'email': 'info@discovered.ae',
                'phone': 'https://www.discovered.ae'},
 'discovered mena': {'addr': 'Jumeirah Bay X3, Cluster X, Jumeirah Lakes Towers (JLT), Dubai, UAE',
                     'email': 'info@discovered.ae',
                     'phone': 'https://discovered.ae'},
 'dyson': {'addr': 'Level 1, Office 112, Building 2, Dubai Design District (d3), Dubai, UAE',
           'email': 'support.uae@dyson.com | dysonprofessionalmea@dyson.com',
           'phone': '+971 4 350 7877 | Toll-Free: 800 39766 | WA: +971 50 851 9526'},
 'edge': {'addr': 'Channel Street, Al Rahah / Rabdan Area, Abu Dhabi, UAE (EDGE Group HQ)',
          'email': 'https://edgegroup.ae/careers',
          'phone': '+971 2 205 6666'},
 'emirates group': {'addr': 'Emirates Group Headquarters, P.O. Box 686, Dubai, UAE',
                    'email': 'https://www.emiratesgroupcareers.com/',
                    'phone': '+971 4 286 4066 | +971 600 555 555'},
 'etihad': {'addr': 'Etihad Airways Head Office, Khalifa City A, P.O. Box 35566, Abu Dhabi, UAE',
            'email': 'https://careers.etihad.com/',
            'phone': '+971 2 511 0000 | +971 600 555 111'},
 'european geosciences': {'addr': 'Khalifa University of Science & Technology, P.O. Box 127788, Abu Dhabi',
                          'email': 'fateh.bouchaala@ku.ac.ae | askhr@ku.ac.ae | careerservices@ku.ac.ae',
                          'phone': '+971 2 312 3333 | +971 2 401 8000'},
 'extreme group': {'addr': 'Dubai, United Arab Emirates (Extreme Group International)',
                   'email': 'info@extremegroupintl.com | https://extremegroupintl.com',
                   'phone': '+971 54 333 2389'},
 'ey': {'addr': 'Nation Towers Tower 2 (26th-27th Fl), Corniche / Office 1603 Tamouh Tower, Al Reem Island, '
                'AUH',
        'email': 'abudhabi@ae.ey.com',
        'phone': '+971 2 417 4400 / +971 2 627 7522'},
 'first abu dhabi': {'addr': 'FAB Al Qurm Business Park, P.O. Box 6316, Abu Dhabi, UAE',
                     'email': 'https://www.bankfab.com (Careers)',
                     'phone': '600 625500 (UAE) | +971 2 681 1511 (AUH Intl)'},
 'fuse energy': {'addr': 'Dubai, UAE (Fuse EV / Energy Tech)',
                 'email': 'info@fuse.ae',
                 'phone': '+971 4 287 9985'},
 'gargash': {'addr': 'Sheikh Zayed Road / Sheikh Rashid Tower, DWTC, P.O. Box 452, Dubai, UAE',
             'email': 'https://www.gargash.ae (HR / CV Portal)',
             'phone': '+971 4 307 5399 / +971 4 294 4294'},
 'grupo casais': {'addr': 'Grupo Casais UAE: Off A18 Mezzanine, Khalidiya Towers, Al Bateen, Abu Dhabi',
                  'email': 'careers@casais.ae | info@casais.ae | commercial@casais.ae',
                  'phone': '800 227247 (800-CASAIS) | +971 4 328 7991'},
 'halian': {'addr': 'Office 08, Al Ferdous Tower, 15th Fl, Salam Street, Abu Dhabi, UAE',
            'email': 'info@halian.com',
            'phone': '+971 4 459 2000'},
 'help ag': {'addr': 'The Galleries, Building 3, 12th Floor, Downtown Jebel Ali, P.O. Box 118600, Dubai, UAE',
             'email': 'info@helpag.com | https://www.helpag.com',
             'phone': '+971 4 440 5666 | Toll-Free: 800 435724 (800-HELPAG)'},
 'hiredbuddy': {'addr': 'Remote UAE / Global AI Training & ML Network',
                'email': 'https://hiredbuddy.com',
                'phone': 'https://hiredbuddy.com'},
 'impactqa': {'addr': 'Abu Dhabi & UAE On-Site QA / AI Quality Delivery',
              'email': 'solutions@impactqa.com',
              'phone': '+1 (737) 282-4688 (Global Engagement Desk)'},
 'inamarca': {'addr': 'Abu Dhabi Emirate, UAE (Hybrid Part-Time)',
              'email': 'Via LinkedIn Direct Apply',
              'phone': 'Via LinkedIn Direct Apply'},
 'inception42': {'addr': '2454 Level 6, Yas Creative Hub Tower 2, Yas Island, Abu Dhabi, UAE (G42 Group)',
                 'email': 'contact@ai71.ai | https://careers.g42.ai/ | https://inception42.ai',
                 'phone': '+971 2 699 2700 (G42 Group)'},
 'jobgether': {'addr': 'UAE Remote / Hybrid Matching Platform',
               'email': 'support@jobgether.com',
               'phone': 'https://jobgether.com'},
 'jumbmedia': {'addr': 'Dubai Silicon Oasis, DDP, Building A1, Dubai, UAE',
               'email': 'info@jumbmedia.com | https://jumbmedia.ae',
               'phone': '+49 162 7817020 (WhatsApp — MD: Clemens Fritsch)'},
 'khalifa university': {'addr': 'Main Campus, P.O. Box 127788, Abu Dhabi, UAE',
                        'email': 'recruitmentteam@ku.ac.ae | askhr@ku.ac.ae | careerservices@ku.ac.ae',
                        'phone': '+971 2 312 3333'},
 'linnk group': {'addr': 'UAE / Dubai STEM Tech Operations (Global HQ: 2 London Bridge, UK)',
                 'email': 'sajad.ali@linnk.com | surjith.cm@linnk.com | info@linnk.com',
                 'phone': '+44 20 3854 3333'},
 'm j n consult arabia': {'addr': 'Al Brashi Bldg, SZR, Dubai (Hirer: TechArabia Office 106 Al Nabooda Bldg, '
                                  'Al Wasl)',
                          'email': 'noor@consultarabia.com | info@techarabia.ae',
                          'phone': '+971 4 339 1144 (MJN) | +971 4 325 2006 / WA: +971 50 899 2276 '
                                   '(TechArabia)'},
 'masdar': {'addr': 'Masdar City, Khalifa City, P.O. Box 54115, Abu Dhabi, UAE',
            'email': 'info@masdar.ae',
            'phone': '+971 2 653 3333 / +971 2 653 6002 | Toll-Free: +971 800 6239'},
 'mass potatato': {'addr': 'Store No. 4, Street 7, Al Qusais Industrial Area 3, P.O. Box 77710, Dubai, UAE',
                   'email': 'mass@dubaipopcorn.ae | https://dubaipopcorn.ae',
                   'phone': '+971 4 263 9330'},
 'mass potato': {'addr': 'Store No. 4, Street 7, Al Qusais Industrial Area 3, P.O. Box 77710, Dubai, UAE',
                 'email': 'mass@dubaipopcorn.ae | https://dubaipopcorn.ae',
                 'phone': '+971 4 263 9330'},
 'mbzuai': {'addr': 'Building 1B, Masdar City, Abu Dhabi, UAE',
            'email': 'info@mbzuai.ac.ae | hr@mbzuai.ac.ae | careerservices@mbzuai.ac.ae | '
                     'https://mbzuai.ac.ae/careers/',
            'phone': '+971 2 811 3333'},
 'metalser': {'addr': 'Grupo Casais UAE: Off A18 Mezzanine, Khalidiya Towers, Al Bateen, Abu Dhabi',
              'email': 'careers@casais.ae | info@casais.ae | commercial@casais.ae',
              'phone': '800 227247 (800-CASAIS) | +971 4 328 7991'},
 'michael page': {'addr': 'Office 202, Al Fattan Currency House, Tower 1, DIFC, P.O. Box 506702, Dubai, UAE',
                  'email': 'clientmiddleeast@michaelpage.ae | https://www.michaelpage.ae',
                  'phone': '+971 4 709 0300'},
 'midis': {'addr': 'Dubai Internet City / Tecom, Barsha Heights | Abu Dhabi Office, UAE',
           'email': 'hr@midisgroup.com | info@midisgroup.com',
           'phone': '+971 4 450 0500 (DXB) | +971 2 613 0000 (AUH)'},
 'millennium': {'addr': 'ICD Brookfield Place, Levels 16 & 26, DIFC, Dubai, UAE',
                'email': 'QuantTalentEUR@mlp.com',
                'phone': '+971 4 410 6613'},
 'mohamed bin zayed': {'addr': 'Building 1B, Masdar City, Abu Dhabi, UAE',
                       'email': 'info@mbzuai.ac.ae | hr@mbzuai.ac.ae | careerservices@mbzuai.ac.ae | '
                                'https://mbzuai.ac.ae/careers/',
                       'phone': '+971 2 811 3333'},
 'mva international': {'addr': 'Dubai Maritime / Executive Search Hub, Dubai, UAE',
                       'email': 'hr-admin@cs-offshore.com | https://mvaheadhunters.com',
                       'phone': '+971 4 447 7838'},
 'nas neuron': {'addr': '2nd Fl, Block A, Technohub 1 / IT Plaza Bldg, Dubai Silicon Oasis, Dubai',
                'email': 'info@nas.ae | letsconnect@nasneuron.com',
                'phone': '+971 4 317 8600 | Toll-Free: 800 2311'},
 'network international': {'addr': 'Abu Dhabi & UAE Payments / Cloud AI Operations',
                           'email': 'merchantHD@network.ae | https://www.network.ae',
                           'phone': '800 4448 / +971 4 316 0182'},
 'new york university abu dhabi': {'addr': 'Saadiyat Island, P.O. Box 129188, Abu Dhabi, UAE',
                                   'email': 'nyuad.careers@nyu.edu | cidsai@nyu.edu',
                                   'phone': '+971 2 628 4000'},
 'ntt': {'addr': 'Office 3602, Sky Tower, Al Reem Island, ADGM, Abu Dhabi / Aurora Tower DIC Dubai',
         'email': 'mena@nttdata.com',
         'phone': '+971 4 429 0696'},
 'omnix': {'addr': 'AUH: 12th Fl, SJ Tower, Airport Rd | DXB HQ: Level 19 & 22, BurJuman Business Tower',
           'email': 'omnixauh@omnix.ae | info@omnix.com',
           'phone': '+971 2 693 2000 (AUH) | +971 4 519 7000 (DXB)'},
 'oracle': {'addr': '5th Floor, Arab Monetary Fund Building, Corniche Road, Abu Dhabi, UAE',
            'email': 'contact@oracle.com | https://careers.oracle.com',
            'phone': '+971 2 203 1900 | +971 4 390 9010'},
 'payward': {'addr': 'ADGM: Unit 811H, Floor 8, Tamouh Tower, Al Reem Island, Abu Dhabi, UAE',
             'email': 'mena@kraken.com',
             'phone': '+971 58 542 3996'},
 'petroleum academic': {'addr': 'Abu Dhabi / UAE Academic Data Science Project',
                        'email': 'Via LinkedIn Direct Apply',
                        'phone': 'Via LinkedIn Direct Apply'},
 'presight': {'addr': 'Floor 17, Al Maqam Tower, ADGM Square, Al Maryah Island, Abu Dhabi, UAE',
              'email': 'https://www.presight.ai/careers',
              'phone': '+971 52 452 9133 | +971 56 411 7152'},
 'qsit': {'addr': 'QSIT / Alkan CIT Abu Dhabi & Dubai Operations (GeoAI & Systems Integration)',
          'email': 'info@alkancit.com',
          'phone': '+20 2 2517 0613 (Group HQ)'},
 'quality standards for information technology': {'addr': 'QSIT / Alkan CIT Abu Dhabi & Dubai Operations '
                                                          '(GeoAI & Systems Integration)',
                                                  'email': 'info@alkancit.com',
                                                  'phone': '+20 2 2517 0613 (Group HQ)'},
 'quantum one': {'addr': '11th Floor, Tamouh Tower, Al Reem Island, Abu Dhabi, UAE',
                 'email': 'ivan_belov@quantumone.ae | info@quantumone.ae',
                 'phone': '+971 25 638598 / +971 2 380 1243'},
 'quantum talent': {'addr': 'Abu Dhabi / UAE AI Platform Advisory & Recruiting',
                    'email': 'Via LinkedIn Direct Apply',
                    'phone': 'Via LinkedIn Direct Apply'},
 'referment': {'addr': 'Dubai, UAE (FinTech & AI Executive Talent Partner)',
               'email': 'https://www.referment.com/',
               'phone': 'https://www.referment.com/'},
 'revolut': {'addr': 'UAE Hub: Central Park Office Towers, DIFC, Dubai & Abu Dhabi Operations',
             'email': 'support@revolut.com',
             'phone': 'https://www.revolut.com/careers'},
 'riskpod': {'addr': 'Dubai Regional Advisory & Compliance Engineering, UAE',
             'email': 'support@riskpod.com',
             'phone': 'Via LinkedIn / RiskPod Portal (https://riskpod.com)'},
 'safe city': {'addr': 'Techno Park, Masdar City / Villa 89 Al Salim St, Khalifa City A, Abu Dhabi, UAE',
               'email': 'info@safecity.com | sales@safecity.com',
               'phone': '+971 2 441 0413'},
 'saniservice': {'addr': 'Suite 115, Al Joud Center, Sheikh Zayed Road, Al Quoz Ind. Area 1, Dubai',
                 'email': 'https://saniservice.com',
                 'phone': '+971 4 321 5505'},
 'sap': {'addr': 'Butterfly Building B, Al Bourooj Street, Dubai Internet City, P.O. Box 118353, Dubai',
         'email': 'Careers@sap.com | https://jobs.sap.com/',
         'phone': '+971 4 440 7222 / +971 4 440 7395'},
 'servtech': {'addr': 'Al Qusais Industrial Area #4, Dubai, UAE',
              'email': 'customerservice@servtech.ae | info@servtech.ae | info@firstservtech.ae',
              'phone': '+971 4 207 3888 / +971 4 235 5660 / +971 4 267 2335'},
 'softserve': {'addr': 'UAE Hub: Dubai Internet City Bldg 16 (Abu Dhabi Enterprise Delivery)',
               'email': 'info@softserveinc.com',
               'phone': 'https://www.softserveinc.com'},
 'solutyics': {'addr': 'UAE / Pakistan Engineering Hub (793-C Block C, Faisal Town, Lahore)',
               'email': 'careers@solutyics.com | info@solutyics.com | rana.rizwan@solutyics.com',
               'phone': '+92 42 3521 8437 | WA: +92 331 645 3646'},
 'stokastra': {'addr': 'Business Bay, Dubai, UAE',
               'email': 'info@stokastracapital.ae',
               'phone': '+971 50 847 6789'},
 'sundus': {'addr': 'Office 18A, Prestige Tower 17, Mohamed Bin Zayed City, Abu Dhabi, UAE',
            'email': 'https://www.sundusglobal.com',
            'phone': '+971 2 672 9100'},
 'talent capital': {'addr': 'Meydan Grandstand 6th Fl / JLT Almas Tower Level 54, Dubai, UAE',
                    'email': 'admin@talentcapital.ae | info@talentcapitalme.com',
                    'phone': '+971 58 648 7886'},
 'techcarrot': {'addr': 'Office 110 & 214, Publishing Pavilion, Dubai Production City, Dubai',
                'email': 'hr@techcarrot.ae | info@techcarrot.ae',
                'phone': '+971 4 243 8579'},
 'technology innovation institute': {'addr': 'P.O. Box 9639, Yas Island / Masdar City, Abu Dhabi, UAE (ATRC)',
                                     'email': 'https://tii.ae/careers | https://tii.ae/contact-us',
                                     'phone': 'https://tii.ae/careers'},
 'tmc middle east': {'addr': 'Mazaya Business Avenue, BB1, JLT / DMCC, Dubai, UAE',
                     'email': 'Abishake.kosman@tmc-employeneurs.com | info.uae@tmc-employeneurs.com',
                     'phone': '+971 4 874 7055'},
 'tour tj': {'addr': 'Sharjah, United Arab Emirates (Foundational AI Startup)',
             'email': 'Apply via LinkedIn Posting',
             'phone': 'Apply via LinkedIn Posting'},
 'unison': {'addr': 'Abu Dhabi Project Site / DXB: Concord Tower 3403, Dubai Media City, UAE',
            'email': 'INFO@unisongroup.com | https://unisongroup.com/',
            'phone': '+971 4 557 8589'},
 'valletta': {'addr': 'Sharjah / UAE Remote (Valletta.Software | AI-Care)',
              'email': 'sales@vallettasoftware.com',
              'phone': 'https://vallettasoftware.com'},
 'valuelabs': {'addr': 'VL Consulting DWC-LLC, Office 418-420 Bldg A4, Business Park, Dubai World Central '
                       '(DWC), Dubai',
               'email': 'contactus@valuelabs.com | https://www.valuelabs.com/careers/',
               'phone': '+971 4 591 8434 | +971 4 457 0300'},
 'wi7 solutions': {'addr': 'Meydan Free Zone, Dubai, UAE',
                   'email': 'connect@wi7solutions.com',
                   'phone': '+971 56 298 2804'},
 'wodoh': {'addr': 'Airport Street, Makin Building, Office 112, Dubai, UAE',
           'email': 'info@wodoh.ae',
           'phone': '+971 4 228 0041 | Mob: +971 54 576 7530'},
 'wollongong': {'addr': 'UOWD Building, Dubai Knowledge Park, P.O. Box 20183, Dubai, UAE',
                'email': 'info@uowdubai.ac.ae | https://www.uowdubai.ac.ae',
                'phone': '+971 4 278 1800 | Toll-Free: 800 8693 (800-UOWD)'},
 'mashreq': {'addr': 'Mashreq HQ, Umniyati St (off Al Asayel St), Burj Khalifa Community, Dubai',
             'email': 'corporate-csu@mashreq.com',
             'phone': '800 2278 | +971 4 424 4763 | +971 4 222 3333'},
 'abu dhabi commercial bank': {'addr': 'ADCB Head Office, Sheikh Zayed Bin Sultan St, Abu Dhabi, UAE',
                               'email': 'contactus@adcb.com | https://www.adcb.com',
                               'phone': '+971 2 696 2222 | 600 502030'},
 'adcb': {'addr': 'ADCB Head Office, Sheikh Zayed Bin Sultan St, Abu Dhabi, UAE',
          'email': 'contactus@adcb.com | https://www.adcb.com',
          'phone': '+971 2 696 2222 | 600 502030'},
 'adnic': {'addr': 'Bldg 403, Khalifa Bin Zayed St, P.O. Box 839, Abu Dhabi, UAE',
           'email': 'info@adnic.ae',
           'phone': '+971 2 408 0100 | 800 8040'},
 'gig gulf': {'addr': 'Floor 39, Churchill Executive Tower, Business Bay, Dubai, UAE',
              'email': 'info.dubai@gig-gulf.com',
              'phone': '+971 4 447 6111 | +971 4 507 4085'},
 'sukoon': {'addr': 'Oman Insurance Bldg, Omar Bin Al Khattab St, Deira, Dubai, UAE',
            'email': 'service@sukoon.com',
            'phone': '+971 4 233 7777 | 800 785666'},
 'aig': {'addr': 'Level 2 Unit 203, Gate Village Bldg 11, DIFC, Dubai, UAE',
         'email': 'CandidateCare@aig.com',
         'phone': '+971 4 509 6060'},
 'zurich': {'addr': 'Unit 601 Level 6 Bldg 6, Emaar Square, Downtown Dubai, UAE',
            'email': 'groupsavingsme@zurich.com',
            'phone': '+971 4 363 4567 | +971 4 425 2300'},
 'metlife': {'addr': '4th Fl New Century City Tower, Port Saeed, Deira, Dubai, UAE',
             'email': 'customerservices.gulf@metlife.ae',
             'phone': '800 6385433 | +971 4 415 4555'},
 'hays': {'addr': 'Hays FZ LLC, Office 2003 Al Thuraya Tower 1, Dubai Media City, Dubai',
          'email': 'jasmine.hart@hays.com | https://www.hays.ae',
          'phone': '+971 4 559 5800'},
 'kearney': {'addr': 'DXB: Unit C1301 Lv 13 Burj Daman, DIFC | AUH: Capital Centre',
             'email': 'https://www.kearney.com/careers',
             'phone': '+971 4 457 5000 (DXB) | +971 2 495 1800 (AUH)'},
 'al-futtaim': {'addr': 'Festival Towers, Dubai Festival City, P.O. Box 152, Dubai, UAE',
                'email': 'https://www.alfuttaim.com',
                'phone': '+971 4 217 7777 | +971 4 706 2300'},
 'to the new': {'addr': 'Sentro Business Center, Office 1107, Sheikh Zayed Road, Dubai, UAE',
                'email': 'connect@tothenew.com',
                'phone': '+971 4 399 9496'},
 'unity infotech': {'addr': 'Office 404, Al Abbas Building, Khalid Bin Al Waleed Rd, Dubai, UAE',
                    'email': 'BGV@unityinfotech.com | https://www.unityinfotech.com',
                    'phone': '+971 4 357 3717'},
 'happiest minds': {'addr': 'Dubai Digital Park (DSO), Bldg A4, Office A4-313, Dubai Silicon Oasis',
                    'email': 'business@happiestminds.com',
                    'phone': '+971 4 547 2539'},
 'ellucian': {'addr': 'Dubai Regional Higher-Ed ERP Hub, Dubai, UAE',
              'email': 'info@elucian.com | https://www.ellucian.com/careers',
              'phone': '+971 4 369 3983'},
 'optimum': {'addr': 'Optimum IT Services LLC: Off 18-17 18th Fl Parklane Towers, Business Bay, Dubai',
             'email': 'uae@theoptimum.net | sales@theoptimum.net',
             'phone': '+971 4 553 1653'},
 'acenet': {'addr': 'Unit A24, Khalidiya Towers Tower A, Al Bateen, Abu Dhabi, UAE',
            'email': 'connect@acenet.io',
            'phone': 'https://acenet.io'},
 'blackstone eit': {'addr': 'Abu Dhabi & Dubai Regional Offices, UAE',
                    'email': 'UAE-Sales@BlackStoneeIT.com | https://blackstoneeit.com',
                    'phone': '+971 2 621 0672'},
 'cmets': {'addr': 'P.O. Box 48301, Musaffah ICAD I, Abu Dhabi & JAFZA, Dubai',
           'email': 'mail@cmetsae.com',
           'phone': '+971 2 559 9549 | +971 55 902 1542'}}

AI_HUBS_DIRECTORY = [('G42 / Inception / ai71',
  'Sovereign AI, LLMs (Jais), Agentic AI & Applied ML',
  'Yas Creative Hub Tower 2, Yas Island / Capital Gate, Abu Dhabi',
  '+971 2 699 2700',
  'contact@ai71.ai | info@inceptioniai.org | https://careers.g42.ai/'),
 ('Core42 / Presight (G42)',
  'AI Cloud, Big Data Analytics & MLOps',
  'Al Khatem Tower ADGM / Abu Dhabi & Dubai Hubs',
  '+971 52 452 9133 | +971 56 411 7152',
  'https://www.core42.ai/ | https://www.presight.ai/careers'),
 ('MBZUAI',
  'AI Research University / Vision, NLP & LLMs',
  'Building 1B, Masdar City, Abu Dhabi, UAE',
  '+971 2 811 3333',
  'hr@mbzuai.ac.ae | natasa.przulj@mbzuai.ac.ae | careerservices@mbzuai.ac.ae'),
 ('Technology Innovation Institute (TII)',
  'Applied AI, Robotics, Autonomous & Quantum Research',
  'P.O. Box 9639, Yas Island, Abu Dhabi, UAE',
  'https://tii.ae/careers',
  'https://tii.ae/contact-us'),
 ('Khalifa University (AI & Robotics)',
  'ML Research, Geophysics AI & Autonomous Systems',
  'P.O. Box 127788, Abu Dhabi, UAE',
  '+971 2 312 3333 | +971 2 401 8000',
  'askhr@ku.ac.ae | careerservices@ku.ac.ae'),
 ('NYU Abu Dhabi (CIDSAI / AI Labs)',
  'AI Research Engineers & Interdisciplinary Data Science',
  'Saadiyat Island, Abu Dhabi, UAE',
  '+971 2 628 4000',
  'yp27@nyu.edu | nyuad.kawader@nyu.edu | ccsad@nyu.edu'),
 ('Dubai AI Campus (DIFC)',
  'GenAI Ecosystem, DIFC AI Startups & Enterprise AI',
  'Innovation One, DIFC, Dubai, UAE',
  '+971 4 362 2222',
  'DubaiAICampus@difc.ae | https://dubaiaicampus.com'),
 ('Moro Hub (Digital DEWA)',
  'Green AI Cloud, Smart Cities & Enterprise Data',
  'Al Jamayel Street, Dubai Marina, Dubai, UAE',
  '+971 4 801 2222',
  'https://www.morohub.com/'),
 ('Talabat / Delivery Hero',
  'Sr. Data Scientists, ML & Marketplace AI',
  'Office B06, City Walk, Dubai, UAE',
  'Corporate Portal',
  'talent.acquisition@talabat.com | inquiries@talabat.com'),
 ('Careem / Yango Group',
  'Applied ML, Routing AI, LLM & Voice AI',
  'Dubai Internet City / One Central Bldg 5, Dubai',
  '+971 4 440 5222 | +971 4 399 5592',
  'go@careem.com | support@yango.com'),
 ('AutoData Middle East',
  'Forward-Deployed AI Engineers & AI Products',
  'Al Shafar Investment Bldg, Dubai, UAE',
  '+971 4 323 0583 | +971 4 427 4060',
  'careers@autodata.ae | info@autodata.ae'),
 ('Emaratech',
  'Lead AI Engineer, Biometrics & GovTech AI',
  '40th Fl Tower B, Business Central Towers, DIC, Dubai',
  '+971 4 547 9400',
  'info@emaratech.ae'),
 ('Brain Co. / Cerebras',
  'AI Supercomputing, Applied ML & Infra Engineers',
  'Abu Dhabi & Dubai Tech Hubs, UAE',
  'https://jobs.ashbyhq.com/brain.co',
  'general@brain.co | info@cerebras.ai'),
 ('SAP / Oracle / BytePlus',
  'Enterprise Applied AI Architects & ML Engineering',
  'Dubai Internet City / Dubai Media City, UAE',
  '+971 4 390 9010 (Oracle)',
  'Careers@sap.com | https://jobs.bytedance.com/'),
 ('Delphi Consulting Middle East',
  'Data & AI Solution Architects (Hiring Dec 23!)',
  '14th Fl Suite 1407, Concord Tower, Dubai Media City',
  '+971 4 320 0033 | +971 55 587 9665',
  'info@delphime.com | info@delphixai.com'),
 ('Nas Neuron Health Services',
  'Senior AI Engineers & Applied Data Science (Hiring!)',
  '2nd Fl Block A, Technohub 1, DSO, Dubai, UAE',
  '+971 4 317 8600 | 800 2311',
  'info@nas.ae | letsconnect@nasneuron.com'),
 ('Quantum One',
  'Industrial AI, Computer Vision & LLMs (Hiring!)',
  'Al Reem Island, Abu Dhabi, UAE',
  '+971 2 563 8598',
  'ivan_belov@quantumone.ae | info@quantumone.ae'),
 ('Aventus / Discovered MENA',
  'Specialized Data, AI & ML Executive Recruiting',
  'Palm Jumeirah / JLT Cluster X, Dubai, UAE',
  '+971 4 449 0100',
  'Abdelaziz@aventusglobal.com | info@discovered.ae'),
 ('MAGNOOS / techcarrot',
  'Data Science, AI Automation & AI Engineering',
  'Addax Tower AUH / Dubai Production City',
  '+971 2 562 7803 | +971 4 243 8579',
  'info@magnoos.com | hr@techcarrot.ae'),
 ('Midis Group / Dicetek LLC',
  'Senior Data Scientists, AI/Robotics & Cloud AI',
  'Barsha Heights / Port Saeed, Dubai, UAE',
  '+971 4 450 0500 | +971 4 299 9002',
  'hr@midisgroup.com | career@dicetekuae.com')]

AUH_ECOSYSTEM_HUBS = [('G42 Group HQ',
  'Sovereign AI Ecosystem Parent',
  'Yas Island / Masdar City, Abu Dhabi',
  '+971 2 699 2700',
  'https://careers.g42.ai/'),
 ('Inception42 (G42)',
  'Foundation LLMs, Applied & Agents',
  '2454 L6 Yas Creative Hub Tower 2, Abu Dhabi',
  '+971 2 699 2700',
  'https://inception42.ai | https://careers.g42.ai/'),
 ('Core42 (G42)',
  'Sovereign AI Cloud & MLOps',
  'Al Khatem Tower, ADGM, Al Maryah Island, AUH',
  '+971 2 699 2700',
  'https://www.core42.ai | https://careers.g42.ai/'),
 ('Presight (G42)',
  'Big Data & Enterprise GenAI',
  'Fl 17, Al Maqam Tower, ADGM, Abu Dhabi',
  '+971 52 452 9133 | +971 56 411 7152',
  'Dir. TA: Monika K. | presight.ai/careers'),
 ('AIQ (ADNOC / G42)',
  'Energy & Industrial AI',
  'ADNOC HQ Plaza Fl 6, Corniche St, Al Bateen, AUH',
  '+971 2 707 8056',
  'https://aiq.ae'),
 ('TII & ai71 (ATRC)',
  'Autonomous Robotics, Falcon LLM',
  'P.O. Box 9639, Yas Island / Masdar City, AUH',
  'https://tii.ae/careers',
  'contact@ai71.ai | https://tii.ae/contact-us'),
 ('MBZUAI',
  'AI University, CV, NLP & Robotics',
  'Building 1B, Masdar City, Abu Dhabi',
  '+971 2 811 3333',
  'info@mbzuai.ac.ae | hr@mbzuai.ac.ae | careerservices@mbzuai.ac.ae'),
 ('Khalifa University',
  'AI, Robotics & ML Research',
  'P.O. Box 127788, Abu Dhabi',
  '+971 2 312 3333',
  'recruitmentteam@ku.ac.ae | askhr@ku.ac.ae'),
 ('NYU Abu Dhabi',
  'CAIR Robotics & CIDSAI Data/AI',
  'Saadiyat Island, P.O. Box 129188, Abu Dhabi',
  '+971 2 628 4000',
  'nyuad.careers@nyu.edu | cidsai@nyu.edu'),
 ('EDGE Group HQ',
  'Defense Autonomy & Principal AI',
  'Channel St, Al Rahah / Rabdan, Abu Dhabi',
  '+971 2 205 6666',
  'https://edgegroup.ae'),
 ('CPX (G42/ATRC)',
  'Cyber AI & Applied Research',
  '4th Fl, Z23, MBZ City, Abu Dhabi',
  '+971 800 2255279',
  'contactus@cpx.net'),
 ('Hub71 (ADGM)',
  'Abu Dhabi AI Startup Hub (200+ Co)',
  'Al Khatem Tower 15th Fl, ADGM, Abu Dhabi',
  '+971 2 632 4123',
  'info@hub71.com'),
 ('Masdar Clean Energy',
  'Grid AI & Sustainability Data Sci',
  'Masdar City, Khalifa City, Abu Dhabi',
  '+971 2 653 3333 | +971 800 6239',
  'info@masdar.ae'),
 ('First Abu Dhabi Bank',
  'AI Innovation Hub (Risk / CRM)',
  'FAB Al Qurm Business Park, Abu Dhabi',
  '600 625500',
  'Rec: Gurpreeth Kalsi | bankfab.com'),
 ('Sundus Recruitment',
  'Abu Dhabi Govt & AI Staffing',
  'Off 18A, Prestige Tower 17, MBZ City, AUH',
  '+971 2 672 9100',
  'https://www.sundusglobal.com'),
 ('Halian Abu Dhabi',
  'AI, Data & Tech Contracting',
  'Off 08, Al Ferdous Tower 15th Fl, Salam St, AUH',
  '+971 4 459 2000',
  'info@halian.com | Rec: Syed Kumail Kazmi')]

TECH_HUBS_DIRECTORY = [('Careem',
  'Full Stack, React, Go, Java & Software Eng',
  'Shatha Tower 40th Fl, Dubai Internet City / Media City',
  '+971 4 440 5222',
  'go@careem.com | https://jobs.careem.com/'),
 ('Property Finder',
  'Frontend React, Full Stack & TypeScript',
  'Shatha Tower Office 1505, Dubai Media City, Dubai',
  '+971 4 556 0300',
  'info@propertyfinder.ae | https://www.propertyfinder.com/careers'),
 ('Tabby',
  'Full Stack, Frontend React Native & Go',
  'in5 Tech Fl 1, Dubai Internet City, Dubai, UAE',
  '+971 4 559 5300',
  'help@tabby.ai | partner@tabby.ai'),
 ('Talabat / Delivery Hero',
  'Frontend Web, Mobile & Senior SWE',
  'Office B06, City Walk, Dubai, UAE',
  'Corporate Portal',
  'talent.acquisition@talabat.com | inquiries@talabat.com'),
 ('Noon',
  'Full Stack, React/Next.js & Software Eng',
  'Emaar Square Bldg 1 / Boulevard Plaza T2, Downtown Dubai',
  '+971 800 38888',
  'care@noon.com | https://www.noon.com/uae-en/careers/'),
 ('Dubizzle Group',
  'Frontend React, Django & Full Stack',
  'Office 504, The Offices 5, One Central, Dubai',
  '+971 4 427 9779',
  'customersupport@dubizzle.com | https://www.dubizzlegroup.com/careers/'),
 ('Checkout.com',
  'Full Stack, .NET, Go & API Engineering',
  'Shatha Tower 16th Fl, Dubai Media City, Dubai',
  'Regional Portal',
  'talent.acquisition@checkout.com | https://www.checkout.com/careers'),
 ('Kitopi',
  'Software Engineer, Full Stack & ERP',
  'One Central, Trade Centre Second, Dubai, UAE',
  '+971 4 283 6766',
  'kitopi@jobs.workablemail.com | info@kitopi.com'),
 ('Dicetek LLC',
  '.NET/Angular, Liferay Full Stack (Hiring Dec 23!)',
  'Office 307 New Century City Tower, Port Saeed, Dubai',
  '+971 4 299 9002',
  'career@dicetekuae.com | ruksana@dicetekuae.com | info@dicetekuae.com'),
 ('Aspire Manpower Services',
  'Full Stack Golang/React/Node (Hiring Dec 23!)',
  'Green Emirates Twr A #1403 AUH / Ibn Battuta #430C DXB',
  '+971 2 666 9097 / +971 4 834 0181',
  'cv@aspirems.ae | info@aspirems.ae (Recruiter: Aiswarya M)'),
 ('ValueLabs (DWC-LLC)',
  'Full Stack React/Node (Hiring Dec 22-23!)',
  'Office 418-420 Bldg A4, Dubai World Central, Dubai',
  '+971 4 591 8434 / +971 4 457 0300',
  'contactus@valuelabs.com | https://www.valuelabs.com/careers/'),
 ('Emirates Group & Adecco IT',
  'Enterprise SWE & Digital Products (Hiring Dec 22!)',
  'Emirates HQ (PO Box 686) / Marina Plaza Dubai Marina',
  '+971 4 286 4066 / +971 4 368 7900',
  'naheeda.kausar@adecco.com | https://www.emiratesgroupcareers.com/')]

BA_BFSI_HUBS_DIRECTORY = [
 ('ADNIC (Abu Dhabi National Insurance)', 'Insurance Core Systems, Claims & Policy BA', 'Bldg 403, Khalifa Bin Zayed St, PO Box 839, Abu Dhabi', '+971 2 408 0100 / 800 8040', 'info@adnic.ae'),
 ('GIG Gulf (ex-AXA Gulf)', 'Insurance, Digital Transformation & Healthcare BA', 'Fl 39 Churchill Executive Tower, Business Bay, Dubai', '+971 4 447 6111 / +971 4 507 4085', 'info.dubai@gig-gulf.com'),
 ('Sukoon Insurance', 'Insurance, Claims, Underwriting & Digital BA', 'Oman Insurance Bldg, Omar Bin Al Khattab St, Deira, Dubai', '+971 4 233 7777 / 800 785666', 'service@sukoon.com'),
 ('AIG MEA Ltd', 'Commercial Insurance, Agile & Policy Systems BA', 'Lv 2 Unit 203, Gate Village Bldg 11, DIFC, Dubai', '+971 4 509 6060', 'CandidateCare@aig.com'),
 ('Zurich Middle East', 'Insurance, Data & Wealth Systems BA', 'Unit 601 Lv 6 Bldg 6, Emaar Square, Downtown Dubai', '+971 4 363 4567 / +971 4 425 2300', 'groupsavingsme@zurich.com'),
 ('MetLife Gulf (UAE HQ)', 'Life & Employee Benefits Insurance BA', '4th Fl New Century City Tower, Port Saeed, Deira, Dubai', '800 6385433 / +971 4 415 4555', 'customerservices.gulf@metlife.ae'),
 ('Marsh Emirates', 'Enterprise Risk, Specialty Insurance & IT BA', 'Al Gurg Tower 3 Deira / Gate Village Bldg 7 DIFC, Dubai', '+971 4 223 7700 / +971 4 327 8700', 'https://www.marsh.com'),
 ('Mashreq Bank', 'Lead Business Analyst & Digital Banking Transformation', 'Umniyati St, Burj Khalifa Community, Dubai', '+971 4 222 3333 / +971 4 424 4763', 'corporate-csu@mashreq.com'),
 ('ADCB', 'Digital Product Owner & Core Banking BA', 'Sheikh Zayed Bin Sultan St, Abu Dhabi', '+971 2 696 2222 / 600 502030', 'contactus@adcb.com'),
 ('Accenture Middle East', 'BFSI, Integration & Insurance BA Consulting', 'Arenco Tower, Sheikh Zayed Road, Dubai, UAE', '+971 4 376 2700', 'https://www.accenture.com/ae-en/careers'),
 ('American Hospital Dubai', 'Healthcare Systems, ERP & Clinical Data BA', 'Oud Metha Road, P.O. Box 5566, Dubai', '+971 4 377 5500 / 800 24392', 'info@ahdubai.com'),
 ('Dicetek LLC', 'Senior BA, Solution Architecture & Banking Agile', 'Office 307-308 New Century City Tower, Port Saeed, Dubai', '+971 4 299 9002', 'career@dicetekuae.com | ruksana@dicetekuae.com | info@dicetekuae.com'),
]


def _nfkc(val: str) -> str:
    return unicodedata.normalize("NFKC", str(val or "")).strip()


def extract_contacts_from_text(text: str) -> tuple[list[str], list[str], list[str]]:
    """Extract clean emails, UAE phones/toll-free numbers, and WhatsApp links from text."""
    text = _nfkc(text)
    if not text:
        return [], [], []
    emails = []
    for raw_email in EMAIL_RE.findall(text):
        cleaned = raw_email.rstrip(".,;:)")
        low = cleaned.lower()
        if any(low.startswith(p) or p in low for p in NOISE_EMAIL_PREFIXES):
            continue
        if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")):
            continue
        if "accommodation" in low or "applicationassistance" in low:
            continue
        emails.append(cleaned)

    phones = {m.strip() for m in UAE_PHONE_RE.findall(text)}
    wa_mention = re.findall(r"(?:whatsapp|whats\s*app|w/a)\s*[:\-]?\s*(\+?[\d\s\-]{8,16})", text, re.I)
    for m in wa_mention:
        if len(re.sub(r"\D", "", m)) >= 8:
            phones.add(f"WhatsApp: {m.strip()}")

    whatsapp_links = sorted(set(WA_LINK_RE.findall(text)))
    return sorted(set(emails)), sorted(phones), whatsapp_links


def lookup_company_contacts(company: str) -> dict:
    """Return best substring match from verified UAE corporate directory."""
    cl = _nfkc(company).lower()
    if not cl or "confidential" in cl:
        return {}
    if cl in ("bankfab", "fab") or "first abu dhabi" in cl:
        return dict(UAE_COMPANY_DIRECTORY.get("first abu dhabi", {}))
    best = None
    for key, val in UAE_COMPANY_DIRECTORY.items():
        if key in cl:
            if best is None or len(key) > len(best[0]):
                best = (key, val)
    return dict(best[1]) if best else {}


def _company_domain_candidates(apply_url: str, company_url: str) -> list[str]:
    roots = []
    for u in (apply_url, company_url):
        if not u or not u.startswith(("http://", "https://")):
            continue
        parsed = urlparse(u)
        host = (parsed.netloc or "").lower().removeprefix("www.")
        if not host or any(host == d or host.endswith("." + d) for d in PORTAL_DOMAINS):
            continue
        roots.append(f"{parsed.scheme}://{parsed.netloc}")
    return list(dict.fromkeys(roots))


def enrich_company_online(
    company: str,
    location: str = "UAE",
    apply_url: str = "",
    company_url: str = "",
    cache: dict | None = None,
) -> dict:
    """
    Lookup verified contacts first, then optionally fetch corporate contact page
    or DuckDuckGo public UAE office phone/email for unknown employers.
    """
    static_hit = lookup_company_contacts(company)
    has_real_phone = bool(static_hit.get("phone")) and any(c.isdigit() for c in static_hit["phone"])
    has_real_email = "@" in (static_hit.get("email") or "")
    if static_hit and (has_real_phone or has_real_email):
        return static_hit

    ck = re.sub(r"\s+", " ", _nfkc(company).lower())
    if not ck or "confidential" in ck:
        return static_hit

    if cache is not None and ck in cache:
        return dict(cache[ck])

    found_emails, found_phones, found_was = [], [], []
    # 1. Direct employer website /contact crawl if apply_url points to a company domain
    for root in _company_domain_candidates(apply_url, company_url)[:1]:
        for path in ("/contact", "/contact-us", ""):
            try:
                resp = requests.get(root + path, headers=HTTP_HEADERS, timeout=5, allow_redirects=True)
                if resp.status_code == 200 and len(resp.text) < 600_000:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    txt = soup.get_text(" ", strip=True)
                    em, ph, wa = extract_contacts_from_text(txt)
                    found_emails.extend(em[:3])
                    found_phones.extend(ph[:3])
                    found_was.extend(wa[:2])
                    if found_phones or found_emails:
                        break
            except Exception:
                continue

    # 2. Fallback DuckDuckGo search for UAE office phone & HR email (fast & polite)
    if not (found_phones and found_emails):
        try:
            import logging
            for noisy in ("ddgs", "primp", "httpx", "urllib3"):
                logging.getLogger(noisy).setLevel(logging.WARNING)
            try:
                from ddgs import DDGS
                results = list(DDGS(timeout=5).text(
                    f'"{company}" {"Abu Dhabi" if "abu dhabi" in (location or "").lower() else "Dubai UAE"} contact phone email +971',
                    max_results=3,
                    backend="duckduckgo,yahoo",
                ))
            except TypeError:
                from duckduckgo_search import DDGS
                results = list(DDGS().text(
                    f'"{company}" {"Abu Dhabi" if "abu dhabi" in (location or "").lower() else "Dubai UAE"} contact phone email +971',
                    max_results=3,
                ))
            blob = " \n ".join(f"{r.get('title', '')} {r.get('body', '')}" for r in results)
            em, ph, wa = extract_contacts_from_text(blob)
            found_emails.extend(em[:2])
            found_phones.extend(ph[:3])
            found_was.extend(wa[:2])
        except Exception:
            pass

    out = dict(static_hit) if static_hit else {}
    if found_phones and not out.get("phone"):
        out["phone"] = " | ".join(list(dict.fromkeys(found_phones))[:3])
    if (found_emails or found_was) and not out.get("email"):
        parts = list(dict.fromkeys(found_emails))[:3] + list(dict.fromkeys(found_was))[:1]
        out["email"] = " | ".join(parts)
    if not out.get("addr") and location:
        out["addr"] = location

    if cache is not None:
        cache[ck] = dict(out)
    return out
