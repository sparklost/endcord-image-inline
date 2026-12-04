# endcord-image-kitty
An extension for [endcord](https://github.com/sparklost/endcord) discord TUI client, that adds drawing discord emoji, profile pictures and inline images using kitty protocol.  
If running in tmux, dont forget to set `allow-passthrough`.  
Also check out sixel image protocol extension: [endcord-image-sixel](https://github.com/sparklost/endcord-image-sixel).

## Installing
See [official extensions documentation](https://github.com/sparklost/endcord/blob/main/docs/extensions.md#installing-extensions) for installing instructions.
Available options:
- Git clone into `Extensions` directory located in endcord config directory.
- Run `endcord -i https://github.com/sparklost/endcord-image-kitty`
- Or use endcord client-side command `install_extension sparklost/endcord-image-kitty`

## Configuration
All extension options are under `[main]` section in endcord config. This extension options are always prefixed with `ext_image_kitty_`.  
Note that many options can significantly impact RAM and CPU usage.

### Settings options
- `ext_image_kitty_emoji = True`  
    Toggle emoji drawing.
- `ext_image_kitty_emoji_large = True`  
    Whether to draw large image emoji when message text only consists of image emoji and spaces.
- `ext_image_kitty_pfp = True`  
    Toggle profile pictures drawing.
- `ext_image_kitty_pfp_round = True`  
    Convert profile pictures to circular shape. Needs either endcord full or medium, or imagemagick or graphicsmagick installed.  
    After toggling this, delete `pfp-small` directory in endcord cache to apply this option.
- `ext_image_kitty_pfp_antialias = True`  
    Antialias circle edge if `ext_image_kitty_pfp_round` is `True`.  
    After toggling this, delete `pfp-small` directory in endcord cache to apply this option.
- `ext_image_kitty_pfp_format_message_shift = [0, 5]`  
    Insert spaces to `format_message` from endcord them config (also to `format_message_color`) to make space for pfp image.  
    Leave like this if you did not change `format_message` in theme.  
    Image is 4x2 cells large and always drawn at x=0 relative to chat left edge, and y=0 relative to message base line.  
    If message base is not in 2 lines (no `\n` in `format_message`), then image is drawn smaller: 2x1 cells.  
    In this example, 5 spaces are inserted at index 0.  
- `ext_image_kitty_pfp_format_message_grouped_shift = [2, 1]`
    Same as above, but for `format_message_grouped`.
- `ext_image_kitty_pfp_format_newline_shift = [2, 1]`
    Same as above but for `format_newline`.
- `ext_image_kitty_inline = True`  
    Toggle sixel inline media drawing. Note that this extension breaks builtin inline media.  
- `inline_media = True`  
    Toggle inline media drawing.
- `inline_media_height = 14`  
    Height of DISPLAYED image in chat. In number of characters.
- `inline_media_download_size = 256`  
    Height of DOWNLOADED image thumb for chat inline media. In pixels.
- `max_media_cache_age = 7`  
    How long to keep cached thumbs for inline images, in days. Set `0` to clear on each new run.
- `media_font_aspect_ratio = None`  
    Aspect ratio of character height / width. It is automatically detected, but if its wrong, set it here to float value eg `2.25`.


## Disclaimer
> [!WARNING]
> Using third-party client is against Discord's Terms of Service and may cause your account to be banned!  
> **Use endcord and/or this extension at your own risk!**  
> If this extension is modified, it may be used for harmful or unintended purposes.  
> **The developer is not responsible for any misuse or for actions taken by users.**  
