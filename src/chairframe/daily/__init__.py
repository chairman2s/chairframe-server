"""The morning page for e-ink frames: a small newspaper, composed once a day for the exact panel (docs/morning-page.md).

    model.py    what is on a page, and the panels it is made for
    ink.py      the inks: exact colours, and how they look on a real panel
    page.py     the layout: an Edition and a Panel become a picture in pure inks
    art.py      pictures in ink, and which photo suits the inks: landscape.py, festive.py, cut.py (strokes), dots.py
    sources.py  calendars (ics.py), weather (met.py) and birthdays, gathered into an Edition
    editions.py when a page is made, and which one a frame gets
    sheet.py    the test sheet, to photograph on a real frame
"""
