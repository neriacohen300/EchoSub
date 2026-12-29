"""The spoken languages EchoSub knows, and how they are written. Must not import Qt."""

from .texts import tr

NAMES = {
    "af": "Afrikaans", "sq": "Albanian", "am": "Amharic", "ar": "Arabic", "hy": "Armenian", "as": "Assamese", "az": "Azerbaijani",
    "ba": "Bashkir", "eu": "Basque", "be": "Belarusian", "bn": "Bengali", "bs": "Bosnian", "br": "Breton", "bg": "Bulgarian",
    "my": "Burmese", "yue": "Cantonese", "ca": "Catalan", "zh": "Chinese", "hr": "Croatian", "cs": "Czech", "da": "Danish",
    "nl": "Dutch", "en": "English", "et": "Estonian", "fo": "Faroese", "fi": "Finnish", "fr": "French", "gl": "Galician",
    "ka": "Georgian", "de": "German", "el": "Greek", "gu": "Gujarati", "ht": "Haitian Creole", "ha": "Hausa", "haw": "Hawaiian",
    "he": "Hebrew", "hi": "Hindi", "hu": "Hungarian", "is": "Icelandic", "id": "Indonesian", "it": "Italian", "ja": "Japanese",
    "jw": "Javanese", "kn": "Kannada", "kk": "Kazakh", "km": "Khmer", "ko": "Korean", "lo": "Lao", "la": "Latin", "lv": "Latvian",
    "ln": "Lingala", "lt": "Lithuanian", "lb": "Luxembourgish", "mk": "Macedonian", "mg": "Malagasy", "ms": "Malay",
    "ml": "Malayalam", "mt": "Maltese", "mi": "Maori", "mr": "Marathi", "mn": "Mongolian", "ne": "Nepali", "no": "Norwegian",
    "nn": "Norwegian Nynorsk", "oc": "Occitan", "ps": "Pashto", "fa": "Persian", "pl": "Polish", "pt": "Portuguese", "pa": "Punjabi",
    "ro": "Romanian", "ru": "Russian", "sa": "Sanskrit", "sr": "Serbian", "sn": "Shona", "sd": "Sindhi", "si": "Sinhala",
    "sk": "Slovak", "sl": "Slovenian", "so": "Somali", "es": "Spanish", "su": "Sundanese", "sw": "Swahili", "sv": "Swedish",
    "tl": "Tagalog", "tg": "Tajik", "ta": "Tamil", "tt": "Tatar", "te": "Telugu", "th": "Thai", "bo": "Tibetan", "tr": "Turkish",
    "tk": "Turkmen", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek", "vi": "Vietnamese", "cy": "Welsh", "yi": "Yiddish", "yo": "Yoruba",
}
NAMES = {code: tr(language) for code, language in NAMES.items()}
FIRST = ("en", "he")  # at the top of lists
RIGHT_TO_LEFT = {"ar", "fa", "he", "ps", "sd", "ur", "yi"}
WITHOUT_SPACES = {"zh", "ja", "th", "lo", "my", "yue"}  # the speech model gives their words without spaces between them
NOT_TRANSLATED = {"as", "bo", "eu", "fo", "haw", "la", "mi", "mt", "sa", "sn", "te", "tg", "tk", "tt"}  # the translation model lacks them
TARGETS = tuple(code for code in NAMES if code not in NOT_TRANSLATED and code not in ("nn", "yue"))  # those two count as no and zh
SENTENCE_END = tuple(".?!…。？！؟۔।")


def name(code: str | None) -> str:
    return NAMES.get(code or "", "")


def join(first: str, second: str, language: str) -> str:
    """Two pieces of text said one after the other."""
    return first + second if not first or not second or language in WITHOUT_SPACES else f"{first} {second}"
