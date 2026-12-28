# The family calendar: from nothing to a wall that works

You need a home server that runs Docker (a Synology or QNAP NAS, Unraid, ZimaOS, a Raspberry Pi 4 or 5, or an old PC
that stays on), with about 1 GB of memory free, and an Android frame, tablet or TV for the wall.

1. **The server.** Paste [`docker-compose.home.yml`](../docker-compose.home.yml) into the server's Docker app and start
   it. The first download is large, so its time depends on your line. On ZimaOS, use [`docker-compose.yml`](../docker-compose.yml)
   with Custom Install.
2. **The family.** Open `http://<the server's address>:8090/family`, and write the names. That browser is let in; every
   other phone and screen needs a code from one that is.
3. **The wall.** Install the ChairFrame app on the screen ([`android/README.md`](../android/README.md)). It looks for the
   server by itself.
4. **The phones.** On the wall: More → Phone. Scan the square with each phone's camera.
5. **The calendars you have.** More → Connect a calendar. Apple needs a password made for this calendar; the page says
   where. Google and Outlook also need a registration ([Google](family-google.md), [Outlook](family-outlook.md)).

The calendar works on the home network without internet. Changes made then are sent to Google, Outlook and Apple when the
line is back. Never open port 8090 to the internet.
