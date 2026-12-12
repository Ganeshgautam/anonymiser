"""Local recognizers. Context-only patterns are suggestions, never proof of identity."""
import re
from functools import lru_cache

# Label context limits false positives for otherwise ambiguous numeric identifiers.
RULES = {
    'EMAIL_ADDRESS': r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b',
    'PHONE_NUMBER': r'(?<!\w)(?:\+61\s?|0)[23478](?:[ -]?\d){8}\b|(?<!\w)(?:\+91[ -]?)?[6-9]\d{9}\b',
    'AU_TFN': r'\b(?:TFN|tax file number)\s*[:#-]?\s*(\d[\d -]{6,12}\d)\b',
    'AU_MEDICARE': r'\b(?:Medicare)\s*[:#-]?\s*(\d[\d -]{8,14}\d)\b',
    'AU_ABN': r'\b(?:ABN)\s*[:#-]?\s*(\d[\d ]{9,13}\d)\b',
    'AU_ACN': r'\b(?:ACN)\s*[:#-]?\s*(\d[\d ]{7,10}\d)\b',
    'AU_BSB': r'\b(?:BSB)\s*[:#-]?\s*(\d{3}[ -]?\d{3})\b',
    'BANK_ACCOUNT': r'\b(?:account(?: number| no\.?)?|a/c)\s*[:#-]?\s*(\d[\d -]{4,20}\d)\b',
    'CREDIT_CARD': r'(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)',
    'IN_AADHAAR': r'\b(?:Aadhaar|Aadhar|UID)\s*[:#-]?\s*([2-9]\d{3}[ -]?\d{4}[ -]?\d{4})\b',
    'IN_PAN': r'\b[A-Z]{5}\d{4}[A-Z]\b',
    'IN_IFSC': r'\b[A-Z]{4}0[A-Z0-9]{6}\b',
    'PASSPORT': r'\b(?:passport(?: number| no\.?)?)\s*[:#-]?\s*([A-Z]{1,2}\d{7})\b',
    'DRIVING_LICENCE': r'\b(?:driv(?:ing|er)[ ’\x27s]*(?:licen[cs]e)?|licen[cs]e)\s*(?:number|no\.?)?\s*[:#-]?\s*([A-Z0-9][A-Z0-9 -]{5,18}[A-Z0-9])\b',
    'IN_VEHICLE': r'\b[A-Z]{2}[ -]?\d{1,2}[ -]?[A-Z]{1,3}[ -]?\d{4}\b',
    'DATE_OF_BIRTH': r'\b(?:DOB|date of birth|born)\s*[:#-]?\s*(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})\b',
    'ADDRESS': r'\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,4}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr)\b',
    'IP_ADDRESS': r'\b(?:\d{1,3}\.){3}\d{1,3}\b',
    'MAC_ADDRESS': r'\b(?:[0-9A-F]{2}:){5}[0-9A-F]{2}\b',
    'URL': r'https?://[^\s<>]+',
    'CREDENTIAL': r'\b(?:api[_ -]?key|password|secret|token)\s*[:=]\s*([^\s,;]+)',
    'SALARY': r'\b(?:salary|income)\s*[:=]?\s*([$₹]?[\d,]+(?:\.\d{2})?)',
    'TRANSACTION_REFERENCE': r'\b(?:reference|transaction id|UTR)\s*[:#=]?\s*([A-Z0-9-]{6,40})',
}


def digits(text):
    return [int(c) for c in text if c.isdigit()]


def valid(category, value):
    d = digits(value)
    if category == 'AU_TFN':
        return len(d) == 9 and sum(a*b for a,b in zip(d, [1,4,3,7,5,8,6,9,10])) % 11 == 0
    if category == 'AU_ABN':
        return len(d) == 11 and (sum(a*b for a,b in zip(d, [10,1,3,5,7,9,11,13,15,17,19])) - 10) % 89 == 0
    if category == 'AU_ACN':
        return len(d) == 9 and (10 - sum(a*b for a,b in zip(d[:8], range(8,0,-1))) % 10) % 10 == d[-1]
    if category == 'AU_MEDICARE':
        return len(d) in (10,11) and d[0] in range(2,7) and sum(a*b for a,b in zip(d[:8], [1,3,7,9,1,3,7,9])) % 10 == d[8]
    if category == 'CREDIT_CARD':
        if not 13 <= len(d) <= 19 or len(set(d)) < 2:
            return False
        return sum((v*2-9 if v*2>9 else v*2) if i % 2 else v for i,v in enumerate(reversed(d))) % 10 == 0
    if category == 'IP_ADDRESS':
        return all(int(v) <= 255 for v in value.split('.'))
    return True


@lru_cache(maxsize=1)
def analyzer():
    # Explicit engine creation prevents Presidio's default model auto-download.
    import spacy
    from presidio_analyzer import AnalyzerEngine
    from presidio_analyzer.nlp_engine import SpacyNlpEngine
    if not spacy.util.is_package('en_core_web_lg'):
        raise RuntimeError('Install en_core_web_lg before enabling NLP')
    engine = SpacyNlpEngine(models=[{'lang_code': 'en', 'model_name': 'en_core_web_lg'}])
    return AnalyzerEngine(nlp_engine=engine, supported_languages=['en'])


def detect(text, custom_words=(), custom_patterns=(), nlp=False):
    found = []
    for category, pattern in RULES.items():
        for match in re.finditer(pattern, text, re.IGNORECASE):
            group = 1 if match.lastindex else 0
            if valid(category, match.group(group)):
                found.append((match.start(group), match.end(group), category, .85))
    for word in custom_words:
        if word.strip():
            for match in re.finditer(re.escape(word.strip()), text, re.IGNORECASE):
                found.append((match.start(), match.end(), 'CUSTOM', 1.0))
    # Literal custom words are exposed over the API. Admin regex rules are loaded
    # from configuration only, avoiding untrusted catastrophic regex execution.
    for pattern in custom_patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            found.append((match.start(), match.end(), 'CUSTOM', .9))
    if nlp:
        for r in analyzer().analyze(text=text, language='en', entities=['PERSON', 'LOCATION', 'ORGANIZATION']):
            found.append((r.start, r.end, r.entity_type, r.score))
    return sorted(set(found))
