"""Named GTK colors shared by the workspace, embedded panels and transient windows."""


# ==========================================
# Function: Keep state colors legible in each base theme while honoring custom accent colors.
# Method: Reserve strong hues for intentional actions, warnings and selected categories.
# ==========================================
def tones(c):
    dark = sum(int(c['canvas'][i:i+2], 16) for i in (1, 3, 5)) < 384
    return dict(zip(('blue', 'green', 'gold', 'violet', 'rose'),
                    ('#8ebbff', '#77cdaf', '#e5bb78', '#c2a2f8', '#ff939c') if dark else
                    ('#275ca5', '#167359', '#915f13', '#7547ae', '#bd3145')))


# ==========================================
# Function: Choose a high-contrast foreground for filled primary controls.
# Method: Compare the relative luminance of the supplied accent with black and white.
# ==========================================
def on_accent(accent):
    rgb = [int(accent[i:i+2], 16)/255 for i in (1, 3, 5)]
    linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
    luminance = sum(weight*v for weight, v in zip((.2126, .7152, .0722), linear))
    if luminance>.21:return '#121319'
    return '#000000' if luminance>=.18 else '#ffffff'


# ==========================================
# Function: Share a solid title background between GTK and the Windows window manager.
# Method: Derive the chrome from the opaque base panel and canvas, independently of panel transparency.
# ==========================================
def chrome(c):
    from .appearance_theme import blend
    return (blend(c['canvas'],c['panel'],.42) if sum(bytes.fromhex(c['canvas'][1:]))<384
            else c['panel'])


# ==========================================
# Function: Resolve all control and background roles from the six saved palette colors.
# Method: Update named colors in one provider so existing widgets and new popups repaint together.
# ==========================================
def stylesheet(c, opacity=100):
    from .appearance_theme import rgba, blend
    fg, panel, canvas, accent = c['text'], c['panel'], c['canvas'], c['accent']
    dark = sum(int(canvas[i:i+2], 16) for i in (1, 3, 5)) < 384
    colors = {
        **c, **tones(c),
        'panel': rgba(panel, opacity),
        'chrome': chrome(c),
        'field': blend(c['surface'], canvas if dark else panel, .64),
        'layer': rgba(c['surface'], max(89, opacity)),
        'hover': rgba(fg, 7 if dark else 6),
        'selected': rgba(accent, 16 if dark else 10),
        'muted': blend(panel, fg, .75),
        'dim': blend(panel, fg, .66),
        'faint': rgba(fg, 9 if dark else 10),
        'pressed': rgba(fg, 12),
        'on_accent': on_accent(accent),
        'shadow': rgba('#000000', 32 if dark else 14),
        'dimmer': rgba('#06070b', 52 if dark else 26),
    }
    return ''.join(f'@define-color tm_{name} {value};\n' for name, value in colors.items())
