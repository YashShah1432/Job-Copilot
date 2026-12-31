"""Indian states and cities, to choose from in the settings and to read forms."""

import re

from job_copilot.core.text import normalise


def _names(listed: str) -> list[str]:
    return [" ".join(name.split()) for name in listed.split(",")]


# Old and other names that job adverts still use, in one spelling each. One word to one word.
CITY_ALIASES = {
    "allahabad": "prayagraj",
    "bangalore": "bengaluru",
    "baroda": "vadodara",
    "belgaum": "belagavi",
    "bombay": "mumbai",
    "calcutta": "kolkata",
    "calicut": "kozhikode",
    "cochin": "kochi",
    "gurgaon": "gurugram",
    "hubli": "hubballi",
    "madras": "chennai",
    "mangalore": "mangaluru",
    "mysore": "mysuru",
    "nasik": "nashik",
    "pondicherry": "puducherry",
    "poona": "pune",
    "trichy": "tiruchirappalli",
    "trivandrum": "thiruvananthapuram",
    "vizag": "visakhapatnam",
}
# Only found while typing: the two names are too different to take one for the other in an advert.
_ALSO_CALLED = {
    "aurangabad": "Chhatrapati Sambhajinagar",
    "banaras": "Varanasi",
    "benares": "Varanasi",
    "gulbarga": "Kalaburagi",
    "osmanabad": "Dharashiv",
    "ahmednagar": "Ahilyanagar",
    "simla": "Shimla",
    "tanjore": "Thanjavur",
    "tuticorin": "Thoothukudi",
    "trichur": "Thrissur",
    "quilon": "Kollam",
    "alleppey": "Alappuzha",
    "palghat": "Palakkad",
    "cannanore": "Kannur",
    "bellary": "Ballari",
    "shimoga": "Shivamogga",
    "tumkur": "Tumakuru",
    "bijapur": "Vijayapura",
    "rajahmundry": "Rajamahendravaram",
    "cuddapah": "Kadapa",
    "panjim": "Panaji",
}

# Where most office jobs are, so these are suggested first.
FOR_JOBS = _names("""
Bengaluru, Hyderabad, Pune, Chennai, Mumbai, Gurugram, Noida, Delhi, Kolkata, Ahmedabad, Kochi,
Thiruvananthapuram, Coimbatore, Indore, Jaipur, Chandigarh, Mohali, Navi Mumbai, Thane, Nagpur,
Vadodara, Bhubaneswar, Visakhapatnam, Mysuru, Lucknow, Surat, Nashik, Gandhinagar, Greater
Noida, Ghaziabad, Faridabad, Mangaluru, Bhopal, Vijayawada, Madurai, Dehradun, Panchkula, Goa,
Ludhiana, Raipur, Ranchi, Patna, Guwahati, Kanpur, Hubballi, Kozhikode, Tiruchirappalli, Salem
""")

_STATES = """
AP Andhra Pradesh: Visakhapatnam, Vijayawada, Guntur, Nellore, Kurnool, Kakinada,
    Rajamahendravaram, Tirupati, Kadapa, Anantapur, Vizianagaram, Eluru, Ongole, Nandyal,
    Machilipatnam, Adoni, Tenali, Proddatur, Chittoor, Hindupur, Bhimavaram, Madanapalle,
    Guntakal, Srikakulam, Dharmavaram, Gudivada, Narasaraopet, Tadipatri, Amaravati, Sri City
AR Arunachal Pradesh: Itanagar, Naharlagun, Pasighat, Tawang
AS Assam: Guwahati, Silchar, Dibrugarh, Jorhat, Nagaon, Tinsukia, Tezpur, Bongaigaon, Dhubri
BR Bihar: Patna, Gaya, Bhagalpur, Muzaffarpur, Purnia, Darbhanga, Bihar Sharif, Arrah,
    Begusarai, Katihar, Munger, Chhapra, Danapur, Saharsa, Hajipur, Sasaram, Dehri, Siwan,
    Motihari, Nawada, Bagaha, Buxar, Kishanganj, Sitamarhi, Jamalpur, Jehanabad
CG Chhattisgarh: Raipur, Bhilai, Bilaspur, Korba, Durg, Raigarh, Rajnandgaon, Jagdalpur,
    Ambikapur, Dhamtari
GA Goa: Goa, Panaji, Margao, Vasco da Gama, Mapusa, Ponda, Verna
GJ Gujarat: Ahmedabad, Surat, Vadodara, Rajkot, Bhavnagar, Jamnagar, Gandhinagar, Junagadh,
    Gandhidham, Anand, Navsari, Morbi, Nadiad, Surendranagar, Bharuch, Mehsana, Bhuj, Porbandar,
    Palanpur, Valsad, Vapi, Ankleshwar, Gondal, Veraval, Godhra, Patan, Kalol, Dahod, Botad,
    Amreli, Himatnagar, Sanand, GIFT City
HR Haryana: Gurugram, Faridabad, Panipat, Ambala, Yamunanagar, Rohtak, Hisar, Karnal, Sonipat,
    Panchkula, Bhiwani, Sirsa, Bahadurgarh, Jind, Thanesar, Kaithal, Rewari, Palwal, Manesar,
    Kurukshetra, Kundli, Dharuhera
HP Himachal Pradesh: Shimla, Solan, Dharamshala, Baddi, Mandi, Kullu, Una, Hamirpur, Palampur,
    Nahan
JH Jharkhand: Ranchi, Jamshedpur, Dhanbad, Bokaro, Deoghar, Hazaribagh, Giridih, Ramgarh,
    Phusro, Medininagar
KA Karnataka: Bengaluru, Mysuru, Hubballi, Dharwad, Mangaluru, Belagavi, Kalaburagi, Davanagere,
    Ballari, Vijayapura, Shivamogga, Tumakuru, Raichur, Bidar, Hosapete, Udupi, Manipal, Hassan,
    Gadag, Chitradurga, Kolar, Mandya, Chikkamagaluru, Bagalkot, Karwar, Hoskote, Devanahalli
KL Kerala: Kochi, Thiruvananthapuram, Kozhikode, Thrissur, Kollam, Kannur, Alappuzha, Kottayam,
    Palakkad, Malappuram, Manjeri, Thalassery, Kasaragod, Pathanamthitta, Kalamassery, Aluva,
    Kakkanad
MP Madhya Pradesh: Indore, Bhopal, Jabalpur, Gwalior, Ujjain, Sagar, Dewas, Satna, Ratlam, Rewa,
    Katni, Singrauli, Burhanpur, Khandwa, Morena, Bhind, Chhindwara, Guna, Shivpuri, Vidisha,
    Damoh, Mandsaur, Khargone, Neemuch, Pithampur, Itarsi, Sehore, Betul
MH Maharashtra: Mumbai, Pune, Nagpur, Thane, Navi Mumbai, Nashik, Chhatrapati Sambhajinagar,
    Pimpri-Chinchwad, Kalyan, Dombivli, Vasai-Virar, Solapur, Mira-Bhayandar, Bhiwandi,
    Amravati, Nanded, Kolhapur, Ulhasnagar, Sangli, Malegaon, Jalgaon, Akola, Latur, Dhule,
    Ahilyanagar, Chandrapur, Parbhani, Ichalkaranji, Jalna, Ambernath, Badlapur, Panvel, Satara,
    Beed, Yavatmal, Gondia, Wardha, Ratnagiri, Baramati, Lonavala, Dharashiv, Nandurbar, Karad,
    Chakan, Hinjawadi
MN Manipur: Imphal
ML Meghalaya: Shillong, Tura
MZ Mizoram: Aizawl, Lunglei
NL Nagaland: Kohima, Dimapur
OD Odisha: Bhubaneswar, Cuttack, Rourkela, Berhampur, Sambalpur, Puri, Balasore, Bhadrak,
    Baripada, Jharsuguda, Angul, Jeypore, Paradip
PB Punjab: Mohali, Ludhiana, Amritsar, Jalandhar, Patiala, Bathinda, Hoshiarpur, Pathankot,
    Moga, Phagwara, Batala, Abohar, Khanna, Zirakpur, Firozpur, Kapurthala, Sangrur, Barnala,
    Ropar
RJ Rajasthan: Jaipur, Jodhpur, Kota, Udaipur, Ajmer, Bikaner, Alwar, Bhilwara, Bharatpur, Sikar,
    Pali, Sri Ganganagar, Beawar, Hanumangarh, Bhiwadi, Chittorgarh, Tonk, Kishangarh,
    Jhunjhunu, Neemrana, Pilani, Jaisalmer, Barmer
SK Sikkim: Gangtok, Namchi
TN Tamil Nadu: Chennai, Coimbatore, Madurai, Tiruchirappalli, Salem, Tiruppur, Erode, Vellore,
    Tirunelveli, Thoothukudi, Hosur, Nagercoil, Thanjavur, Dindigul, Cuddalore, Kanchipuram,
    Karur, Kumbakonam, Tiruvannamalai, Sivakasi, Karaikudi, Ooty, Pollachi, Namakkal,
    Rajapalayam, Pudukkottai, Sriperumbudur, Chengalpattu, Tiruvallur, Krishnagiri, Ambur
TS Telangana: Hyderabad, Secunderabad, Warangal, Nizamabad, Karimnagar, Khammam, Ramagundam,
    Mahbubnagar, Nalgonda, Adilabad, Suryapet, Siddipet, Miryalaguda, Sangareddy, Mancherial
TR Tripura: Agartala
UP Uttar Pradesh: Noida, Lucknow, Greater Noida, Ghaziabad, Kanpur, Agra, Varanasi, Prayagraj,
    Meerut, Bareilly, Aligarh, Moradabad, Saharanpur, Gorakhpur, Jhansi, Firozabad,
    Muzaffarnagar, Mathura, Ayodhya, Rampur, Shahjahanpur, Hapur, Etawah, Mirzapur, Bulandshahr,
    Sambhal, Amroha, Hardoi, Fatehpur, Raebareli, Sitapur, Bahraich, Unnao, Jaunpur, Lakhimpur,
    Hathras, Banda, Pilibhit, Barabanki, Gonda, Mainpuri, Lalitpur, Etah, Deoria, Ghazipur,
    Sultanpur, Azamgarh, Bijnor, Basti, Ballia
UK Uttarakhand: Dehradun, Haridwar, Roorkee, Haldwani, Rudrapur, Kashipur, Rishikesh, Nainital,
    Pantnagar, Almora
WB West Bengal: Kolkata, Howrah, Durgapur, Asansol, Siliguri, Kharagpur, Bardhaman, Malda,
    Baharampur, Habra, Haldia, Kalyani, Jalpaiguri, Darjeeling, Bankura, Krishnanagar, Raiganj,
    Midnapore, Cooch Behar, Balurghat, Salt Lake, New Town, Bidhannagar, Serampore
DL Delhi: Delhi, New Delhi, Delhi NCR
CH Chandigarh: Chandigarh
JK Jammu and Kashmir: Srinagar, Jammu, Anantnag, Baramulla, Udhampur, Kathua, Sopore
LA Ladakh: Leh, Kargil
LD Lakshadweep: Kavaratti
PY Puducherry: Puducherry, Karaikal, Yanam
AN Andaman and Nicobar Islands: Port Blair
DH Dadra and Nagar Haveli and Daman and Diu: Silvassa, Daman, Diu
"""
# The code of each state, its name and its cities.
_LISTED = [
    (code, state, _names(cities))
    for code, state, cities in re.findall(
        r"^([A-Z]{2}) ([^:]+): ([^:]+)$(?=\n[A-Z]{2} |\n\Z)", _STATES, re.M
    )
]
STATE_CODES = {code: state for code, state, _ in _LISTED}
# Codes that were changed, or that some forms use instead.
_OTHER_CODES = {"TG": "Telangana", "OR": "Odisha", "UT": "Uttarakhand", "CT": "Chhattisgarh"}


def indian_cities() -> list[dict[str, str]]:
    """Every city with its state and its other names, those with the most jobs first."""
    states = {city: state for _, state, cities in _LISTED for city in cities}
    others: dict[str, list[str]] = {city: [] for city in states}
    by_words = {normalise(city): city for city in states}
    named = {old: by_words[new] for old, new in CITY_ALIASES.items()} | _ALSO_CALLED
    for old, city in named.items():
        others[city].append(old.title())
    rank = {city: n for n, city in enumerate(FOR_JOBS)}
    ordered = sorted(states, key=lambda city: (rank.get(city, len(rank)), city))
    return [
        {"name": city, "state": states[city], "also": ", ".join(others[city])} for city in ordered
    ]


def state_names(answer: str) -> list[str]:
    """The other way to write an Indian state: "Maharashtra" for "MH", and the other way round."""
    wanted = normalise(answer)
    codes = {normalise(code): state for code, state in (_OTHER_CODES | STATE_CODES).items()}
    if wanted in codes:
        return [codes[wanted]]
    return [code for code, state in STATE_CODES.items() if normalise(state) == wanted]
