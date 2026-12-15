"""The Google apps the settings show as cards even before their module is installed (with Install): their module
declares the rest (scopes, settings) through google.connector._google_app_specs once installed."""
CATALOG = {
    # one card for every app reading a Gmail mailbox (Gmail's emails, Google Voice's texts): one switch, one access
    "gmail": {"label": "Gmail", "module": "cfd_channel_gmail", "sequence": 10,
              "description": "Gmail mailboxes read and answered: emails (Gmail channel), Google Voice texts "
                             "(Google Voice channel)."},
    # Google Contacts and Google Calendar are the connector's own (contacts.py, calendar_sync.py)
    "maps": {"label": "Google Maps", "module": "mtbg_tours_google_maps", "sequence": 40, "needs_account": False,
             "uses_maps_key": True,
             "description": "Address search on forms, pickup points as map links and pictures."},
    "reviews": {"label": "Google Business Profile", "module": "mtbg_tours_reviews", "sequence": 50,
                "description": "Your Google Business Profile reviews, synced every day into Reviews (read only)."},
    "pagespeed": {"label": "PageSpeed Insights", "module": "mtbg_tours_page_speed", "sequence": 60,
                  "needs_account": False, "uses_server_key": True,
                  "description": "The website's speed, measured every night by Google (Lighthouse) for Page Speed's "
                                 "speed log."},
}

# the Google Cloud APIs each app needs switched on in the project (Set up Google › APIs: one link each)
APIS = {
    "gmail": [("gmail.googleapis.com", "Gmail API")],
    "contacts": [("people.googleapis.com", "People API")],
    "calendar": [("calendar-json.googleapis.com", "Google Calendar API")],
    "maps": [("places.googleapis.com", "Places API (New)"), ("geocoding-backend.googleapis.com", "Geocoding API"),
             ("static-maps-backend.googleapis.com", "Maps Static API"),
             ("maps-backend.googleapis.com", "Maps JavaScript API")],
    # Business Profile APIs are granted by Google on request (the project's access form) before they can be enabled
    "reviews": [("mybusinessaccountmanagement.googleapis.com", "My Business Account Management API"),
                ("mybusinessbusinessinformation.googleapis.com", "My Business Business Information API"),
                ("mybusiness.googleapis.com", "Google My Business API (reviews)")],
    "pagespeed": [("pagespeedonline.googleapis.com", "PageSpeed Insights API")],
    "search_console": [("searchconsole.googleapis.com", "Google Search Console API")],
}

# an app with Google Photos access (photoslibrary scopes, any app code): the API it needs and what its card says
PHOTOS_APIS = [("photoslibrary.googleapis.com", "Photos Library API")]
PHOTOS_NOTE = ("Google Photos: the Photos Library API must be enabled in the Google Cloud project. Google lets the app "
               "see only the albums and photos it created itself; a share link is made in Google Photos "
               "(Share › Create link) and pasted in Odoo.")

# what an app shows only after its first read from Google (Set up Google's last step: say so, and open it there)
FIRST_SYNC = {
    "contacts": "Nothing is copied to Google until Copy to Google: Open the card's settings, switch the copy on, "
                "Reconnect the account once, Count first, then Copy to Google. After that what changes is sent every "
                "hour.",
    "calendar": "Nothing is copied until a calendar is chosen: Open the card's settings, Load calendars (or "
                "Create calendar), choose it, Save (with Writes allowed). After that Odoo's changes go within the "
                "minute; nothing is read back from Google (Odoo is the master).",
    "reviews": "No review comes in until the review account finds its locations: Reviews › Accounts › the Google "
               "account › Find Locations, then Sync Now. After that the reviews sync every day.",
    "search_console": "Nothing is in the Search Console reports until the property is chosen: Open, choose the "
                      "property (sc-domain: preferred), Save. The last 16 months then come in over the next hours, "
                      "and the last days are read again every night.",
    "gmail": "New mail arrives within a few minutes of signing in. Older mail: Communication Flows › Channels › "
             "Gmail (or Google Voice) › history sync, for the period you choose.",
}
