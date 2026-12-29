"""Receives sound and playback position from the browser extension. Must not import Qt."""

PORT = 47823
EXTENSION = "nejcfjnmmimpjfhidjfienmgjmapdljg"  # follows from the key in extension/manifest.json
EXTENSIONS = (EXTENSION,)  # a store gives its copy another identity: add that here
