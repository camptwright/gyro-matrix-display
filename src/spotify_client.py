import spotipy
from spotipy.oauth2 import SpotifyOAuth
import logging
import json
import os

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# Suppress spotipy.cache_handler warnings about not being able to write cache
logging.getLogger("spotipy.cache_handler").setLevel(logging.ERROR)

# Define paths relative to this file's location
CONFIG_DIR = os.path.join(os.path.dirname(__file__), "..", "config")
SECRETS_PATH = os.path.join(CONFIG_DIR, "config_secrets.json")
SPOTIFY_AUTH_CACHE_PATH = os.path.join(CONFIG_DIR, "spotify_auth.json")  # Explicit cache path for token

# Resolve to absolute paths
CONFIG_DIR = os.path.abspath(CONFIG_DIR)
SECRETS_PATH = os.path.abspath(SECRETS_PATH)
SPOTIFY_AUTH_CACHE_PATH = os.path.abspath(SPOTIFY_AUTH_CACHE_PATH)


class SpotifyClient:
    def __init__(self):
        self.client_id = None
        self.client_secret = None
        self.redirect_uri = None
        self.scope = "user-read-currently-playing user-read-playback-state user-modify-playback-state"
        self.sp = None
        self.load_credentials()
        if self.client_id and self.client_secret and self.redirect_uri:
            # Attempt to authenticate once using the cache path
            self._authenticate()
        else:
            logging.warning("Spotify credentials not loaded. Spotify client will not be functional.")

    def load_credentials(self):
        if not os.path.exists(SECRETS_PATH):
            logging.error(f"Secrets file not found at {SECRETS_PATH}. Spotify features will be unavailable.")
            return

        try:
            with open(SECRETS_PATH, "r") as f:
                secrets = json.load(f)
                music_secrets = secrets.get("music", {})
                self.client_id = music_secrets.get("SPOTIFY_CLIENT_ID")
                self.client_secret = music_secrets.get("SPOTIFY_CLIENT_SECRET")
                self.redirect_uri = music_secrets.get("SPOTIFY_REDIRECT_URI")
                if not all([self.client_id, self.client_secret, self.redirect_uri]):
                    logging.warning(
                        "One or more Spotify credentials missing in config_secrets.json. Spotify will be unavailable."
                    )
        except json.JSONDecodeError:
            logging.error(f"Error decoding JSON from {SECRETS_PATH}. Spotify will be unavailable.")
        except Exception as e:
            logging.error(f"Error loading Spotify credentials: {e}. Spotify will be unavailable.")

    def _authenticate(self):
        """Initializes Spotipy with SpotifyOAuth, relying on a cached token."""
        if not self.client_id or not self.client_secret or not self.redirect_uri:
            logging.warning("Cannot authenticate Spotify: credentials missing.")
            return

        # ---- START DIAGNOSTIC BLOCK ----
        logging.info(f"SpotifyClient using cache path: {SPOTIFY_AUTH_CACHE_PATH}")
        if os.path.exists(SPOTIFY_AUTH_CACHE_PATH):
            logging.info(f"DIAG: Cache file {SPOTIFY_AUTH_CACHE_PATH} EXISTS.")
            # Log effective UID of the current process
            euid = os.geteuid()
            logging.info(f"DIAG: Current process Effective UID: {euid}")

            try:
                stat_info = os.stat(SPOTIFY_AUTH_CACHE_PATH)
                logging.info(
                    f"DIAG: Cache file stat: UID={stat_info.st_uid}, GID={stat_info.st_gid}, Mode={oct(stat_info.st_mode)}"
                )

                # Explicit check if EUID is the owner and has read permission
                if euid == stat_info.st_uid and (stat_info.st_mode & 0o400):  # 0o400 is S_IRUSR
                    logging.info("DIAG: Effective UID is owner AND has read permission (stat).")
                elif (stat_info.st_mode & 0o040) and euid in os.getgroups():  # Check group read
                    logging.info("DIAG: Effective UID is in group AND group has read permission (stat).")
                elif stat_info.st_mode & 0o004:  # Check other read
                    logging.info("DIAG: Others have read permission (stat).")
                else:
                    logging.warning("DIAG: Stat check indicates NO READ PERMISSION for effective UID.")

                # Attempt to open and read directly
                with open(SPOTIFY_AUTH_CACHE_PATH, "r") as f_test:
                    content_preview = f_test.read(120)  # Read a bit more
                    logging.info(
                        f"DIAG: Cache file manual read successful. Content (first 120 chars): '{content_preview}'"
                    )
                    if not content_preview.strip():
                        logging.warning("DIAG: Cache file IS EMPTY or whitespace only (manual inspection).")
            except Exception as e_diag:
                logging.error(f"DIAG: Error during diagnostic check/read of cache file: {e_diag}")
        else:
            logging.warning(f"DIAG: Cache file {SPOTIFY_AUTH_CACHE_PATH} does NOT exist when _authenticate is called.")
        # ---- END DIAGNOSTIC BLOCK ----

        try:
            # Check if cache file exists first
            if not os.path.exists(SPOTIFY_AUTH_CACHE_PATH):
                logging.warning(
                    f"No Spotify token cache file found at {SPOTIFY_AUTH_CACHE_PATH}. Run authenticate_spotify.py if needed."
                )
                self.sp = None
                return

            # Use the explicit cache path. Spotipy will try to load/refresh token from here.
            auth_manager = SpotifyOAuth(
                client_id=self.client_id,
                client_secret=self.client_secret,
                redirect_uri=self.redirect_uri,
                scope=self.scope,
                cache_path=SPOTIFY_AUTH_CACHE_PATH,  # Use the defined cache path
                open_browser=False,
            )

            # Create Spotify client with the auth manager
            # Spotipy will automatically load and refresh the token from cache if possible
            self.sp = spotipy.Spotify(auth_manager=auth_manager)

            # Try making a lightweight call to verify if the token is valid
            # If this fails, we'll catch it and mark as not authenticated
            try:
                self.sp.current_user()  # This will raise an exception if token is invalid/expired
                logging.info("Spotify client initialized and authenticated using cached token.")
            except (EOFError, KeyboardInterrupt, SystemExit):
                # These errors occur when Spotipy tries to do interactive auth in a non-interactive environment
                # The token might still be valid, so we'll keep the client but log a warning
                logging.warning(
                    "Could not verify token interactively (running in service mode). Token may still be valid - will try to use it."
                )
                # Don't set sp to None - let it try to use the token when actually needed
            except spotipy.exceptions.SpotifyException as spotify_error:
                # Spotify API error - token might be expired or invalid
                if spotify_error.http_status in [401, 403]:
                    logging.warning(
                        f"Spotify authentication error (token may be expired): {spotify_error}. Run authenticate_spotify.py if needed."
                    )
                    self.sp = None
                else:
                    # Other API error - might be temporary, keep the client
                    logging.warning(
                        f"Spotify API error during verification: {spotify_error}. Will try to use token anyway."
                    )
            except Exception as verify_error:
                # Other validation error - might be network or other issue
                logging.warning(f"Token validation failed: {verify_error}. Will try to use token anyway.")
                # Don't set sp to None - let it try to use the token when actually needed
        except Exception as e:
            logging.warning(
                f"Spotify client initialization/authentication failed: {e}. Run authenticate_spotify.py if needed."
            )
            self.sp = None  # Ensure sp is None if auth fails

    def is_authenticated(self):
        """Checks if the client is currently considered authenticated and usable."""
        return self.sp is not None  # Relies on _authenticate setting sp to None on failure

    # Removed get_auth_url method - this is now handled by authenticate_spotify.py

    def _try_refresh_token(self):
        """Attempt to refresh the token using the refresh_token from cache."""
        if not os.path.exists(SPOTIFY_AUTH_CACHE_PATH):
            return False

        try:
            # Load token from cache
            with open(SPOTIFY_AUTH_CACHE_PATH, "r") as f:
                token_data = json.load(f)

            refresh_token = token_data.get("refresh_token")
            if not refresh_token:
                logging.debug("No refresh token available for automatic refresh")
                return False

            # Create auth manager and refresh
            auth_manager = SpotifyOAuth(
                client_id=self.client_id,
                client_secret=self.client_secret,
                redirect_uri=self.redirect_uri,
                scope=self.scope,
                cache_path=SPOTIFY_AUTH_CACHE_PATH,
                open_browser=False,
            )

            # Refresh the token
            new_token_info = auth_manager.refresh_access_token(refresh_token)
            if new_token_info:
                # Recreate the Spotify client with refreshed token
                self.sp = spotipy.Spotify(auth_manager=auth_manager)
                logging.info("Spotify token refreshed successfully using refresh_token")
                return True
        except Exception as e:
            logging.debug(f"Could not refresh token automatically: {e}")

        return False

    def get_current_track(self):
        """Fetches the currently playing track from Spotify."""
        if not self.is_authenticated():  # Check our internal state
            # Do not attempt to re-authenticate here. User must run authenticate_spotify.py
            # logging.debug("Spotify not authenticated. Cannot fetch track. Run authenticate_spotify.py if needed.")
            return None

        try:
            track_info = self.sp.current_playback()
            if track_info and track_info["item"]:
                return track_info
            else:
                return None
        except (EOFError, KeyboardInterrupt, SystemExit) as e:
            # Spotipy tried to do interactive auth - try to refresh token automatically
            logging.debug(f"Spotify tried interactive auth (EOF), attempting automatic token refresh: {e}")
            if self._try_refresh_token():
                # Retry the API call after refresh
                try:
                    track_info = self.sp.current_playback()
                    if track_info and track_info["item"]:
                        return track_info
                except Exception as retry_error:
                    logging.debug(f"Error after token refresh: {retry_error}")
            else:
                logging.debug("Token refresh failed. Token may be expired. Run authenticate_spotify.py to refresh.")
            return None
        except spotipy.exceptions.SpotifyException as e:
            logging.error(f"Spotify API error when fetching current track: {e}")
            # If it's an auth error (e.g. token revoked server-side), try to refresh
            if e.http_status == 401 or e.http_status == 403:
                logging.debug("Spotify token expired (401/403), attempting automatic refresh")
                if self._try_refresh_token():
                    # Retry after refresh
                    try:
                        track_info = self.sp.current_playback()
                        if track_info and track_info["item"]:
                            return track_info
                    except Exception as retry_error:
                        logging.debug(f"Error after token refresh: {retry_error}")
                else:
                    logging.warning(
                        "Spotify authentication error (token may be revoked or expired). Please re-run authenticate_spotify.py."
                    )
                    self.sp = None  # Mark as not authenticated
            return None
        except Exception as e:  # Catch other potential errors (network, etc.)
            # Check if it's an EOF error that wasn't caught above
            error_str = str(e)
            if "EOF" in error_str or "reading a line" in error_str:
                logging.debug(f"Spotify token refresh requires interactive auth: {e}. Attempting automatic refresh.")
                if self._try_refresh_token():
                    # Retry after refresh
                    try:
                        track_info = self.sp.current_playback()
                        if track_info and track_info["item"]:
                            return track_info
                    except Exception as retry_error:
                        logging.debug(f"Error after token refresh: {retry_error}")
                else:
                    logging.debug("Token refresh failed. Run authenticate_spotify.py to refresh.")
                return None
            logging.error(f"Unexpected error fetching current track from Spotify: {e}")
            return None

    def play_pause(self):
        """Toggle play/pause on the current device"""
        if not self.is_authenticated():
            logging.warning("Spotify not authenticated. Cannot control playback.")
            return False

        try:
            # Get current playback state
            playback = self.sp.current_playback()
            if playback and playback.get("is_playing"):
                # Currently playing, pause it
                self.sp.pause_playback()
                logging.info("Spotify playback paused")
                return True
            else:
                # Currently paused, play it
                self.sp.start_playback()
                logging.info("Spotify playback started")
                return True
        except Exception as e:
            logging.error(f"Error toggling Spotify playback: {e}")
            return False

    def skip_next(self):
        """Skip to next track"""
        if not self.is_authenticated():
            logging.warning("Spotify not authenticated. Cannot skip track.")
            return False

        try:
            self.sp.next_track()
            logging.info("Spotify skipped to next track")
            return True
        except Exception as e:
            logging.error(f"Error skipping to next track: {e}")
            return False

    def skip_previous(self):
        """Skip to previous track"""
        if not self.is_authenticated():
            logging.warning("Spotify not authenticated. Cannot skip track.")
            return False

        try:
            self.sp.previous_track()
            logging.info("Spotify skipped to previous track")
            return True
        except Exception as e:
            logging.error(f"Error skipping to previous track: {e}")
            return False


# Example Usage (for testing, adapt to new auth flow)
# if __name__ == '__main__':
#     # First, ensure you have run authenticate_spotify.py successfully as the user.
#     client = SpotifyClient()
#     if client.is_authenticated():
#         print("Spotify client is authenticated.")
#         track = client.get_current_track()
#         if track:
#             print(json.dumps(track, indent=2))
#         else:
#             print("No track currently playing or error fetching.")
#     else:
#         print("Spotify client not authenticated. Please run src/authenticate_spotify.py as the correct user.")
