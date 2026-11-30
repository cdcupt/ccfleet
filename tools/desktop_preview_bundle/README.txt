CC Fleet Antigravity Desktop Preview 0.1.0 for macOS

Open Google's native Antigravity chat on your MacBook and verify that your paired Fleet slot can request a local file edit. The slot returns scripted responses. This preview makes zero Google model calls. Live subscription chat is outside its scope.

Setup on your MacBook

1. Install Google's Antigravity desktop app in Applications from https://antigravity.google/download . You also need Python 3.9 or newer and OpenSSH. This preview was tested with Antigravity 2.36.0 on Apple silicon.

2. Download and unzip CCFleet-Antigravity-Desktop-Preview.zip in Downloads. Open Terminal and run the following command.

   bash "$HOME/Downloads/CCFleet-Antigravity-Desktop-Preview/start-preview.sh"

   If you extracted the folder somewhere else, run bash start-preview.sh from that folder. The ZIP includes the CC Fleet pairing client. On first use, paste your own Gemini setup code at the hidden prompt. Get the code at https://ccfleet.io/account/gemini#subscription . A previously paired MacBook uses its saved pairing.

3. In the new Antigravity window, enter the exact sentence printed in Terminal. Select "Yes, allow this time" when asked to read and edit the temporary ccfleet-native-proof.txt file. The chat shows the completion message and the change. Close the test window when you're done.

The runner uses a temporary Antigravity profile, a one-session local gateway key, and the MacBook's existing Fleet pairing. No Cloud billing setup is required.

With Antigravity installed somewhere else, run these commands in the extracted folder:

   python3 -I laptop/ccfleet pair gemini
   python3 -I tools/antigravity_desktop_preview.py --app "/path/to/Antigravity.app"
