import base64
import glob
import importlib.util
import logging
import os
import queue
import sys
import threading

from endcord import formatter, peripherals, terminal_utils, tui, utils

EXT_NAME = "Image Kitty"
EXT_VERSION = "0.2.0"
EXT_ENDCORD_VERSION = "1.6.0"
EXT_DESCRIPTION = "An extension that adds drawing discord emoji, profile pictures and inline images using kitty protocol"
EXT_SOURCE = "https://github.com/sparklost/endcord-image-kitty"
logger = logging.getLogger(__name__)
support_media = importlib.util.find_spec("PIL") is not None

START_IMAGE_IDS = {"emoji": 4000, "emoji_assist": 4500, "image": 5000, "pfp": 5500}
IMAGE_SIZES = [16, 20, 22, 24, 28, 32, 40, 44, 48, 56, 60, 64, 80, 96, 100, 128, 160, 240, 254]


def check_kitty():
    """Check if kitty protocol is supported"""
    response = terminal_utils.query_terminal(b"\x1b_Gi=1,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\\x1b[c")
    return "OK" in response


def kitty_upload_png(path, image_id):
    """Upload base64 encoded png into kitty image cache, return image height in pixels"""
    with open(path, "rb") as f:
        png_data = f.read()
    payload = base64.b64encode(png_data).decode("ascii")
    for i in range(0, len(payload), 4096):
        chunk = payload[i:i + 4096]
        more = 1 if i + 4096 < len(payload) else 0
        if i == 0:
            header = f"a=t,f=100,q=2,i={image_id},m={more}"
        else:
            header = f"m={more}"
        os.write(sys.stdout.fileno(), f"\033_G{header};{chunk}\033\\".encode())
    return int.from_bytes(png_data[20:24], "big")


def kitty_upload_image(path, image_id):
    """Upload base64 encoded any image into kitty image cache"""
    from PIL import Image
    try:
        img = Image.open(path).convert("RGBA")
    except Exception:
        return False
    w_px, h_px = img.size
    payload = base64.b64encode(img.tobytes()).decode("ascii")
    for i in range(0, len(payload), 4096):
        chunk = payload[i:i + 4096]
        more = 1 if i + 4096 < len(payload) else 0
        if i == 0:
            header = f"a=t,f=32,q=2,s={w_px},v={h_px},i={image_id},m={more}"
        else:
            header = f"m={more}"
        os.write(sys.stdout.fileno(), f"\033_G{header};{chunk}\033\\".encode())
    return True


def kitty_draw_image_by_id(image_id, x, y, w=None, h=None, cut_y=None, cut_h=None, z=-1):
    """Draw previously uploaded image by its id"""
    header = f"a=p,q=2,z={z},i={image_id}"
    if w is not None:
        header += f",c={w}"
    if h is not None:
        header += f",r={h}"
    if cut_y is not None:
        header += f",y={cut_y}"
    if cut_h is not None:
        header += f",h={cut_h}"
    # \0337 is remember cursor, \0338 is restore cursor, \033[y,x]H is move cursor
    os.write(sys.stdout.fileno(), f"\0337\033[{y+1};{x+1}H\033_G{header}\033\\\0338".encode())


def kitty_delete_images_by_id(image_id):
    """Delete all images with this id and remove it from memory"""
    os.write(sys.stdout.fileno(), f"\033_Ga=d,d=I,q=2,i={image_id}\033\\".encode())


def kitty_clear_images_by_id(image_id):
    """Delete all images with this id but keep image in memory"""
    os.write(sys.stdout.fileno(), f"\033_Ga=d,d=i,q=2,i={image_id}\033\\".encode())


class Extension:
    """Main extension class"""

    def __init__(self, app):
        self.app = app
        self.tui = app.tui
        self.run = True
        if tui.uses_gtkcurses or not check_kitty():
            logger.warning("No kitty image protocol support detected in this terminal")
            self.run = False
            self.tui.kitty_supported = False
        else:
            self.tui.kitty_supported = True
        self.cell_w, self.cell_h = terminal_utils.get_font_size()
        if not self.cell_w:
            self.run = False

        if not self.run:
            del type(self).on_chat_update
            del type(self).on_chat_draw
            del type(self).on_assist
            del type(self).on_extra_window_draw
            del type(self).on_extra_window_remove
            del type(self).on_force_redraw
            return

        # emoji
        self.post_one_reaction_len = len(self.app.config["format_one_reaction"].split("%reaction")[-1])
        self.enable_emoji = self.app.config.get("ext_image_kitty_emoji", True)
        self.large_emoji = self.app.config.get("ext_image_kitty_emoji_large", True)
        if self.enable_emoji:
            self.app.placeholder_emoji = True
            self.app.formatter.placeholder_emoji = "  "
            self.app.formatter.large_emoji = self.large_emoji

        # pfp
        self.enable_pfp = self.app.config.get("ext_image_kitty_pfp", True)
        self.round = app.config.get("ext_image_kitty_pfp_round", True)
        self.antialias = app.config.get("ext_image_kitty_pfp_antialias", True)
        self.pfp_size = 1
        if self.enable_pfp:
            self.pfp_size = self.shift_formats()
        app.formatter.calculate_lengths()
        app.keep_avatars = True
        self.my_avatar_id = None
        self.image_type = "webp" if support_media else "png"
        self.image_size = min(self.pfp_size * self.cell_h, self.pfp_size * 2 * self.cell_w)
        self.image_size = min((x for x in IMAGE_SIZES if x >= self.image_size), default=None)
        self.pfp_cache_path = os.path.expanduser(os.path.join(peripherals.cache_path, "pfp-small"))
        self.image_cache_path = os.path.expanduser(os.path.join(peripherals.cache_path, "images"))

        # inline images
        self.enable_inline = self.app.config.get("ext_image_kitty_inline", True) and self.app.config["inline_media"]
        self.inline_media_quality = self.app.config["inline_media_quality"]
        if self.inline_media_quality not in ("lossless", "low", "high"):
            self.inline_media_quality = "low"
        if self.enable_inline:
            self.app.placeholder_images = True
            self.app.formatter.placeholder_images = self.app.config["inline_media_height"]
            self.app.inline_media = False

        self.chat_map = []
        self.assist_data = []
        self.update = threading.Event()
        self.images = {}   # image key: kitty image id
        self.images_lock = threading.Lock()
        self.scales = {}   # image key: scale of downloaded image relative to its size in cells
        self.image_heights = {}   # image key: png height in pixels
        self.pfp_pos_cache = []
        self.emoji_pos_cache = []
        self.image_pos_cache = {}   # image key: (rel_y, rel_x, h, w)
        self.assist_pos_cache = []
        self.prev_chat_index = None
        self.prev_chat_hw = None
        self.prev_win_hw = self.tui.screen_hw
        self.prev_assist_type = None
        self.prev_extra_index = None
        self.force_draw = False
        self.download_queue = queue.Queue()
        threading.Thread(target=self.downloader, daemon=True).start()
        threading.Thread(target=self.worker, daemon=True).start()


    def shift_formats(self):
        """Make room for pfp in message formats, returns pfp height in rows"""
        app = self.app
        message_shift = app.config.get("ext_image_kitty_pfp_format_message_shift", (0, 5))
        format_message = app.config["format_message"]
        app.formatter.format_message = format_message[:message_shift[0]] + (" " * message_shift[1]) + format_message[message_shift[0]:]
        app.formatter.color_message = formatter.shift_formats(app.formatter.color_message, message_shift[0], message_shift[1])
        app.formatter.color_mention_message = formatter.shift_formats(app.formatter.color_mention_message, message_shift[0], message_shift[1])
        if "\n" in app.formatter.format_message:
            grouped_shift = app.config.get("ext_image_kitty_pfp_format_message_grouped_shift", (2, 1))
            format_message_grouped = app.config["format_message_grouped"]
            app.formatter.format_message_grouped = format_message_grouped[:grouped_shift[0]] + (" " * grouped_shift[1]) + format_message_grouped[grouped_shift[0]:]
            app.formatter.color_message_grouped = formatter.shift_formats(app.formatter.color_message_grouped, grouped_shift[0], grouped_shift[1])
            app.formatter.color_mention_message_grouped = formatter.shift_formats(app.formatter.color_mention_message_grouped, grouped_shift[0], grouped_shift[1])
            newline_shift = app.config.get("ext_image_kitty_pfp_format_newline_shift", (2, 1))
            format_newline = app.config["format_newline"]
            app.formatter.format_newline = format_newline[:newline_shift[0]] + (" " * newline_shift[1]) + format_newline[newline_shift[0]:]
            app.formatter.color_newline = formatter.shift_formats(app.formatter.color_newline, newline_shift[0], newline_shift[1])
            app.formatter.color_mention_newline = formatter.shift_formats(app.formatter.color_mention_newline, newline_shift[0], newline_shift[1])
            pfp_size = 2
        else:
            pfp_size = 1
        app.formatter.calculate_lengths()
        app.keep_avatars = True
        return pfp_size


    def on_main(self):
        """Store my avatar id"""
        self.my_avatar_id = self.app.my_user_data["extra"].get("my_avatar_id")


    def on_chat_update(self, chat, chat_format, chat_map):   # noqa
        """Get new chat map"""
        self.chat_map = chat_map
        self.update.set()


    def on_assist(self, assist_data, assist_type):
        """Get new assist data"""
        if assist_type == 3:
            self.assist_data = assist_data
            self.update.set()
        else:
            self.assist_data = []
            if self.prev_assist_type != assist_type:
                self.prev_assist_type = assist_type
                self.update.set()


    def on_chat_draw(self):
        """Re-calculate image positions and draw them"""
        if not self.force_draw and self.prev_chat_index == self.tui.chat_index and self.prev_chat_hw == self.tui.chat_hw:
            return
        if self.tui.disable_drawing:
            return
        if self.prev_win_hw != self.tui.screen_hw:
            self.prev_win_hw = self.tui.screen_hw
            self.reupload_all()
        with self.tui.lock:
            with self.images_lock:
                chat_ids = [i for k, i in self.images.items() if k[0] != "emoji_assist"]
            for kitty_image_id in chat_ids:
                kitty_clear_images_by_id(kitty_image_id)
            self.draw_chat_images()
        self.prev_chat_index = self.tui.chat_index
        self.prev_chat_hw = self.tui.chat_hw


    def on_extra_window_draw(self):
        """Draw images on extra window"""
        if not self.tui.win_extra_window or self.tui.disable_drawing:
            return
        if self.tui.extra_index != self.prev_extra_index:
            self.prev_extra_index = self.tui.extra_index
            self.update.set()
            return
        with self.tui.lock:
            with self.images_lock:
                assist_ids = [i for k, i in self.images.items() if k[0] == "emoji_assist"]
            for kitty_image_id in assist_ids:
                kitty_clear_images_by_id(kitty_image_id)
            self.draw_assist_images()


    def on_extra_window_remove(self):
        """Clear images from extra window when its removed"""
        self.assist_data = []
        self.assist_pos_cache = []
        self.prev_assist_type = None
        with self.images_lock:
            assist_keys = [k for k in self.images if k[0] == "emoji_assist"]
            assist_ids = [self.images.pop(k) for k in assist_keys]
            for key in assist_keys:
                self.image_heights.pop(key, None)
        for kitty_image_id in assist_ids:
            kitty_delete_images_by_id(kitty_image_id)


    def on_force_redraw(self):
        """When curses screen.clear(), kitty images are cleared too so redraw them"""
        self.reupload_all()


    def reupload_all(self):
        """Delete all images and trigger reupload"""
        with self.images_lock:
            all_ids = list(self.images.values())
            self.images.clear()
            self.scales.clear()
            self.image_heights.clear()
        with self.tui.lock:
            for kitty_image_id in all_ids:
                kitty_clear_images_by_id(kitty_image_id)
                kitty_delete_images_by_id(kitty_image_id)
        self.pfp_pos_cache = []
        self.emoji_pos_cache = []
        self.image_pos_cache = {}
        self.assist_pos_cache = []
        self.update.set()


    def get_free_id(self, kind):
        """Get first free id for this kind of image, images lock must be held"""
        start = START_IMAGE_IDS[kind]
        ids = sorted(i for k, i in self.images.items() if k[0] == kind)
        for i in range(len(ids) - 1):
            if ids[i + 1] != ids[i] + 1:
                return ids[i] + 1
        if start not in ids:
            return start
        return start + len(ids)


    def draw_cropped(self, key, x, rel_y, h, w, img_scale, z):
        """Draw image h rows tall, cropped by rows hidden above and below the chat"""
        kitty_image_id = self.images.get(key)
        if not kitty_image_id:
            return
        chat_y = self.tui.win_chat.getbegyx()[0]
        chat_h = self.tui.chat_hw[0]
        subtitle_line = bool(self.tui.win_subtitle_line)
        abs_y = chat_h - (rel_y - self.tui.chat_index - self.tui.have_title - subtitle_line + 1)
        if abs_y - chat_y <= -h or abs_y >= chat_h + 1 + subtitle_line:
            return
        cut_y = None
        cut_h = None
        h_1 = None   # so kitty wont fit image to height causing it to deform
        if abs_y > chat_h - h + 1 + subtitle_line:
            cut_h = int(min(h, chat_h - abs_y + 1 + subtitle_line) * self.cell_h * img_scale) + subtitle_line
        if abs_y <= subtitle_line:
            cut_y = int(((-abs_y * self.cell_h) + self.cell_h * (1 + subtitle_line)) * img_scale)
            abs_y = chat_y
        kitty_draw_image_by_id(kitty_image_id, x=x, y=abs_y, w=w, h=h_1, cut_y=cut_y, cut_h=cut_h, z=z)


    def draw_chat_emoji(self, key, abs_x, abs_y, large):
        """Draw emoji in chat, large emoji is cut in half on chat top and bottom edge"""
        kitty_image_id = self.images.get(key)
        if not kitty_image_id:
            return
        subtitle_line = bool(self.tui.win_subtitle_line)
        top = subtitle_line + 1
        last = self.tui.chat_hw[0] + self.tui.have_title + subtitle_line - 1
        if not large:
            if top <= abs_y <= last:
                kitty_draw_image_by_id(kitty_image_id, x=abs_x, y=abs_y, w=None, h=1)
            return
        rows = [y for y in (abs_y, abs_y + 1) if top <= y <= last]
        if len(rows) == 2:
            kitty_draw_image_by_id(kitty_image_id, x=abs_x, y=abs_y, w=4, h=2)
        elif rows:
            height = self.image_heights.get(key)
            if height:
                half = height // 2
                cut_y = 0 if rows[0] == abs_y else half
                kitty_draw_image_by_id(kitty_image_id, x=abs_x, y=rows[0], w=4, h=1, cut_y=cut_y, cut_h=half)


    def draw_chat_images(self, only=None):
        """Draw all visible images in chat, or only the one with this key, tui lock must be held"""
        chat_x = self.tui.win_chat.getbegyx()[1]
        chat_h = self.tui.chat_hw[0]
        subtitle_line = bool(self.tui.win_subtitle_line)
        for rel_y, rel_x, key, large in self.emoji_pos_cache:
            if only and key != only:
                continue
            abs_y = chat_h - (rel_y - self.tui.chat_index - self.tui.have_title - subtitle_line + 1)
            self.draw_chat_emoji(key, chat_x + rel_x, abs_y, large)
        for key, (rel_y, rel_x, h, w) in self.image_pos_cache.items():
            if only and key != only:
                continue
            self.draw_cropped(key, chat_x + rel_x, rel_y, h, w, self.scales.get(key, 1), z=-1)
        for rel_y, key in self.pfp_pos_cache:
            if only and key != only:
                continue
            self.draw_cropped(key, chat_x, rel_y, self.pfp_size, self.pfp_size * 2, 1, z=0)


    def draw_assist_images(self, only=None):
        """Draw all visible emoji in extra window, or only the one with this key, tui lock must be held"""
        if not self.tui.win_extra_window:
            return
        extra_win_y, extra_win_x = self.tui.win_extra_window.getbegyx()
        h = self.tui.win_extra_window.getmaxyx()[0]
        for y, key, extra_w in self.assist_pos_cache:
            if only and key != only:
                continue
            kitty_image_id = self.images.get(key)
            if not kitty_image_id:
                continue
            rel_y = y - self.tui.extra_index
            if rel_y + 1 >= h or rel_y < 0:
                continue
            kitty_draw_image_by_id(kitty_image_id, x=extra_win_x + 1 + 2 * extra_w, y=extra_win_y + rel_y + 1, w=None, h=1)


    def request_image(self, key, *args):
        """Assign kitty id and queue image for download if its not already requested"""
        with self.images_lock:
            if key in self.images:
                return
            self.images[key] = self.get_free_id(key[0])
        self.download_queue.put((key, args))


    def get_message_user(self, line_map):
        """Get user id and avatar id of the message on this line"""
        if not line_map[1]:
            return None, None
        try:
            message = self.app.messages[line_map[0]]
        except IndexError:
            return None, None
        user_id = message["user_id"]
        avatar_id = message.get("avatar")
        if not avatar_id and user_id == self.app.my_id:
            avatar_id = self.my_avatar_id
        return user_id, avatar_id


    def get_pfp_path(self, user_id, avatar_id):
        """Get path of profile picture from cache or download it, rounded if enabled"""
        if not os.path.exists(self.pfp_cache_path):
            os.makedirs(self.pfp_cache_path)
        image_path = utils.search_pfp_cache(self.pfp_cache_path, f"{avatar_id}*", avatar_id)
        if not image_path:
            image_path = self.app.discord.get_pfp(user_id, avatar_id, size=self.image_size, img_type=self.image_type, save_path=self.pfp_cache_path, keepalive=True)
            if image_path and not avatar_id:
                image_path = peripherals.resize_image(image_path, h=self.image_size, w=self.image_size)
        if image_path and self.round:
            try:
                image_path = peripherals.make_round_image(image_path, antialias=self.antialias)
            except Exception as e:
                logger.error(f"Error converting image: {e}")
        return image_path


    def worker(self):
        """Thread that finds visible images, requests missing ones and drops unused ones"""
        while self.run:
            self.update.wait()
            self.update.clear()
            visible = set()
            new_pfp_pos_cache = []
            new_emoji_pos_cache = []
            new_image_pos_cache = {}
            new_assist_pos_cache = []
            self.force_draw = False

            chat_w = self.tui.chat_hw[1]
            for rel_y, line_map in enumerate(self.chat_map):
                if not line_map:
                    continue

                # pfp
                user_id, avatar_id = self.get_message_user(line_map) if self.enable_pfp else (None, None)
                if user_id:
                    key = ("pfp", avatar_id or user_id)
                    self.request_image(key, user_id, avatar_id)
                    visible.add(key)
                    new_pfp_pos_cache.append((rel_y, key))

                # emoji in chat
                if not self.enable_emoji:
                    iterable = ()
                elif line_map[3]:
                    iterable = line_map[3]
                elif line_map[5] and line_map[5][2]:
                    iterable = line_map[5][2]
                else:
                    iterable = ()
                for emoji in iterable:
                    if line_map[3]:
                        _, rel_x, emoji_id = emoji
                        rel_x -= 1 + self.post_one_reaction_len
                        large = False
                    else:
                        rel_x, end_x, emoji_id = emoji
                        large = self.large_emoji and end_x - rel_x == 4   # upper row of large emoji
                    if not emoji_id or rel_x >= chat_w - 1 or len(emoji_id) < 5:
                        continue
                    key = ("emoji", emoji_id)
                    self.request_image(key)
                    visible.add(key)
                    new_emoji_pos_cache.append((rel_y, rel_x, key, large))

                # inline images
                img_pos = line_map[5][5] if self.enable_inline and line_map[5] else None
                if img_pos and len(img_pos) == 4:
                    rel_x, w, embed_idx, h = img_pos
                    try:
                        message = self.app.messages[line_map[0]]
                        embed = message["embeds"][embed_idx]
                    except IndexError:
                        continue
                    message_id = message["id"]
                    image_id = f"{message_id}_{embed_idx}"
                    embed_name = embed["name"]
                    draw = not (embed_name and embed_name.startswith("SPOILER_"))
                    if not draw:
                        draw = 1000 + embed_idx in message.get("spoiled", [])
                    img_h, img_w = embed["hw"]
                    if not draw or img_h == 0 or img_w == 0:
                        continue
                    key = ("image", image_id)

                    # download and cache (disk and ram)
                    if key not in self.images:
                        img_url = embed["proxy_url"]
                        scale = min(h * self.cell_h / img_h, w * self.cell_w / img_w, 1)
                        img_w = round(img_w * scale)
                        img_h = round(img_h * scale)
                        img_scale = 1

                        img_format = "webp" if support_media else "png"
                        img_quality = "lossless" if support_media and "//media." in img_url else self.inline_media_quality
                        if img_url.endswith("&"):
                            img_url += "="
                        if "?" not in img_url:
                            img_url += "?"

                        # reuse larger cached image or delete smaller
                        for path in glob.glob(os.path.join(self.image_cache_path, f"{image_id}_*")):
                            try:
                                filename = os.path.splitext(os.path.basename(path))[0]
                                _, _, new_w, new_h = filename.split(".")[0].split("_")
                                if int(new_w) >= img_w:
                                    img_w = int(new_w)
                                    img_scale = int(new_h) / img_h
                                    img_h = int(new_h)
                                    break
                                else:
                                    os.remove(path)
                                    break   # assuming only one can exist
                            except Exception:
                                pass

                        img_url = f"{img_url}&format={img_format}&quality={img_quality}&width={img_w}&height={img_h}"
                        img_name = f"{image_id}_{img_w}_{img_h}.{img_format}"
                        self.scales[key] = img_scale
                        self.request_image(key, img_url, img_name)
                    visible.add(key)
                    new_image_pos_cache[key] = (rel_y, rel_x, h, w)   # topmost line wins

            # emoji in extra window with emoji assist
            if self.enable_emoji and self.tui.win_extra_window:
                h = self.tui.win_extra_window.getmaxyx()[0]
                for num, line in enumerate(self.assist_data):
                    rel_y = num - self.tui.extra_index
                    if rel_y < 0 or not line[1].startswith("<:"):
                        continue
                    if rel_y + 1 >= h:
                        break
                    emoji_id = line[1].split(":")[-1][:-1]
                    extra_w = line[0].startswith("** ")
                    key = ("emoji_assist", emoji_id)
                    self.request_image(key)
                    visible.add(key)
                    new_assist_pos_cache.append((num, key, extra_w))

            # update changed images
            if new_pfp_pos_cache != self.pfp_pos_cache or new_emoji_pos_cache != self.emoji_pos_cache or new_image_pos_cache != self.image_pos_cache:
                self.pfp_pos_cache = new_pfp_pos_cache
                self.emoji_pos_cache = new_emoji_pos_cache
                self.image_pos_cache = new_image_pos_cache
                self.force_draw = True
                self.on_chat_draw()
            if new_assist_pos_cache != self.assist_pos_cache:
                self.assist_pos_cache = new_assist_pos_cache
                self.on_extra_window_draw()

            # delete unused cache
            deleted_kitty = []
            with self.images_lock:
                for key in [k for k in self.images if k not in visible]:
                    deleted_kitty.append(self.images.pop(key))
                    self.scales.pop(key, None)
                    self.image_heights.pop(key, None)
            with self.tui.lock:
                for kitty_image_id in deleted_kitty:
                    kitty_delete_images_by_id(kitty_image_id)


    def downloader(self):
        """Download images, upload them to kitty and draw them"""
        while self.run:
            key, args = self.download_queue.get()

            if key[0] == "pfp":
                image_path = self.get_pfp_path(*args)
            elif key[0] == "image":
                img_url, img_name = args
                image_path = self.app.discord.get_file(img_url, self.image_cache_path, file_name=img_name, cache=True, keepalive=True)
            else:
                image_path = self.app.discord.get_emoji(key[1], img_type="png", cache=os.path.join(peripherals.cache_path, "emoji"), keepalive=True)
            if not image_path:
                continue

            # use latest id, in case something changed during download
            kitty_image_id = self.images.get(key)
            if not kitty_image_id:
                continue
            with self.tui.lock:
                if key[0] in ("emoji", "emoji_assist") or not support_media:
                    height = kitty_upload_png(image_path, kitty_image_id)
                    self.image_heights[key] = height
                    success = height > 0
                else:
                    success = kitty_upload_image(image_path, kitty_image_id)
            if not success or key not in self.images or self.tui.disable_drawing:
                continue

            # draw only the new image, others are already on screen
            with self.tui.lock:
                if key[0] == "emoji_assist":
                    self.draw_assist_images(only=key)
                else:
                    self.draw_chat_images(only=key)
