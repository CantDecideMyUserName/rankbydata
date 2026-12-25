_TABLE = """
afg af Afghanistan
ala ax Aland Islands
alb al Albania
dza dz Algeria
asm as American Samoa
and ad Andorra
ago ao Angola
aia ai Anguilla
ata aq Antarctica
atg ag Antigua and Barbuda
arg ar Argentina
arm am Armenia
abw aw Aruba
aus au Australia
aut at Austria
aze az Azerbaijan
bhs bs Bahamas
bhr bh Bahrain
bgd bd Bangladesh
brb bb Barbados
blr by Belarus
bel be Belgium
blz bz Belize
ben bj Benin
bmu bm Bermuda
btn bt Bhutan
bol bo Bolivia
bes bq Caribbean Netherlands
bih ba Bosnia and Herzegovina
bwa bw Botswana
bvt bv Bouvet Island
bra br Brazil
iot io British Indian Ocean Territory
vgb vg British Virgin Islands
brn bn Brunei
bgr bg Bulgaria
bfa bf Burkina Faso
bdi bi Burundi
cpv cv Cape Verde
khm kh Cambodia
cmr cm Cameroon
can ca Canada
cym ky Cayman Islands
caf cf Central African Republic
tcd td Chad
chl cl Chile
chn cn China
cxr cx Christmas Island
cck cc Cocos (Keeling) Islands
col co Colombia
com km Comoros
cog cg Congo
cod cd Congo (DRC)
cok ck Cook Islands
cri cr Costa Rica
civ ci Cote d'Ivoire
hrv hr Croatia
cub cu Cuba
cuw cw Curacao
cyp cy Cyprus
cze cz Czechia
dnk dk Denmark
dji dj Djibouti
dma dm Dominica
dom do Dominican Republic
ecu ec Ecuador
egy eg Egypt
slv sv El Salvador
gnq gq Equatorial Guinea
eri er Eritrea
est ee Estonia
swz sz Eswatini
eth et Ethiopia
flk fk Falkland Islands
fro fo Faroe Islands
fji fj Fiji
fin fi Finland
fra fr France
guf gf French Guiana
pyf pf French Polynesia
atf tf French Southern Territories
gab ga Gabon
gmb gm Gambia
geo ge Georgia
deu de Germany
gha gh Ghana
gib gi Gibraltar
grc gr Greece
grl gl Greenland
grd gd Grenada
glp gp Guadeloupe
gum gu Guam
gtm gt Guatemala
ggy gg Guernsey
gin gn Guinea
gnb gw Guinea-Bissau
guy gy Guyana
hti ht Haiti
hmd hm Heard and McDonald Islands
hnd hn Honduras
hkg hk Hong Kong
hun hu Hungary
isl is Iceland
ind in India
idn id Indonesia
irn ir Iran
irq iq Iraq
irl ie Ireland
imn im Isle of Man
isr il Israel
ita it Italy
jam jm Jamaica
jpn jp Japan
jey je Jersey
jor jo Jordan
kaz kz Kazakhstan
ken ke Kenya
kir ki Kiribati
xkk xk Kosovo
kwt kw Kuwait
kgz kg Kyrgyzstan
lao la Laos
lva lv Latvia
lbn lb Lebanon
lso ls Lesotho
lbr lr Liberia
lby ly Libya
lie li Liechtenstein
ltu lt Lithuania
lux lu Luxembourg
mac mo Macao
mdg mg Madagascar
mwi mw Malawi
mys my Malaysia
mdv mv Maldives
mli ml Mali
mlt mt Malta
mhl mh Marshall Islands
mtq mq Martinique
mrt mr Mauritania
mus mu Mauritius
myt yt Mayotte
mex mx Mexico
fsm fm Micronesia
mda md Moldova
mco mc Monaco
mng mn Mongolia
mne me Montenegro
msr ms Montserrat
mar ma Morocco
moz mz Mozambique
mmr mm Myanmar
nam na Namibia
nru nr Nauru
npl np Nepal
nld nl Netherlands
ncl nc New Caledonia
nzl nz New Zealand
nic ni Nicaragua
ner ne Niger
nga ng Nigeria
niu nu Niue
nfk nf Norfolk Island
prk kp North Korea
mkd mk North Macedonia
mnp mp Northern Mariana Islands
nor no Norway
omn om Oman
pak pk Pakistan
plw pw Palau
pse ps Palestine
pan pa Panama
png pg Papua New Guinea
pry py Paraguay
per pe Peru
phl ph Philippines
pcn pn Pitcairn Islands
pol pl Poland
prt pt Portugal
pri pr Puerto Rico
qat qa Qatar
reu re Reunion
rou ro Romania
rus ru Russia
rwa rw Rwanda
blm bl Saint Barthelemy
shn sh Saint Helena
kna kn Saint Kitts and Nevis
lca lc Saint Lucia
maf mf Saint Martin
spm pm Saint Pierre and Miquelon
vct vc Saint Vincent and the Grenadines
wsm ws Samoa
smr sm San Marino
stp st Sao Tome and Principe
sau sa Saudi Arabia
sen sn Senegal
srb rs Serbia
syc sc Seychelles
sle sl Sierra Leone
sgp sg Singapore
sxm sx Sint Maarten
svk sk Slovakia
svn si Slovenia
slb sb Solomon Islands
som so Somalia
zaf za South Africa
sgs gs South Georgia
kor kr South Korea
ssd ss South Sudan
esp es Spain
lka lk Sri Lanka
sdn sd Sudan
sur sr Suriname
sjm sj Svalbard and Jan Mayen
swe se Sweden
che ch Switzerland
syr sy Syria
twn tw Taiwan
tjk tj Tajikistan
tza tz Tanzania
tha th Thailand
tls tl Timor-Leste
tgo tg Togo
tkl tk Tokelau
ton to Tonga
tto tt Trinidad and Tobago
tun tn Tunisia
tur tr Turkey
tkm tm Turkmenistan
tca tc Turks and Caicos Islands
tuv tv Tuvalu
vir vi U.S. Virgin Islands
umi um U.S. Outlying Islands
uga ug Uganda
ukr ua Ukraine
are ae United Arab Emirates
gbr gb United Kingdom
usa us United States
ury uy Uruguay
uzb uz Uzbekistan
vut vu Vanuatu
vat va Vatican City
ven ve Venezuela
vnm vn Vietnam
wlf wf Wallis and Futuna
esh eh Western Sahara
yem ye Yemen
zmb zm Zambia
zwe zw Zimbabwe
zzz - Unknown Region
"""

COUNTRIES = {}
for _line in _TABLE.strip().splitlines():
    _a3, _a2, _name = _line.split(" ", 2)
    COUNTRIES[_a3] = ("" if _a2 == "-" else _a2, _name)

DEVICE_LABELS = {"DESKTOP": "Desktop", "MOBILE": "Mobile", "TABLET": "Tablet"}


def country_info(code):
    code = (code or "").lower()
    return COUNTRIES.get(code, ("", code.upper()))


def country_name(code):
    return country_info(code)[1]


def device_label(code):
    code = (code or "").upper()
    return DEVICE_LABELS.get(code, code.title())
