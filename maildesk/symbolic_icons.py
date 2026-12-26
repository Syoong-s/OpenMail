"""Tint TeleMail's monochrome SVGs using the current GTK foreground."""
import ctypes as C
from functools import lru_cache

from .platform_native import load_library

P, I, D = C.c_void_p, C.c_int, C.c_double


# ==========================================
# Function: Select line art that should follow its button or label color.
# Method: Leave the application logo, previews and explicitly colored status and file art intact.
# ==========================================
def symbolic(path):
    return (path.parent.name == 'icons' and path.suffix == '.svg'
            and not path.stem.startswith(('file-', 'inbox-preview-'))
            and not path.stem.endswith('-active') and path.stem != 'contact-starred')


# ==========================================
# Function: Share one draw hook across all themed GtkImage instances.
# Method: Mask the current GTK color with the cached pixbuf alpha without per-widget callbacks or recolored copies.
# ==========================================
@lru_cache(maxsize=1)
def draw_icon():
    gtk, gdk, pixels, cairo = (load_library(key) for key in ('gtk','gdk','pixbuf','cairo'))
    for lib, methods in (
        (gtk, {'gtk_image_get_pixbuf': (P,P), 'gtk_widget_get_style_context': (P,P),
               'gtk_style_context_get_state': (I,P), 'gtk_style_context_get_color': (None,P,I,P),
               'gtk_widget_get_allocated_width': (I,P), 'gtk_widget_get_allocated_height': (I,P)}),
        (pixels, {'gdk_pixbuf_get_width': (I,P), 'gdk_pixbuf_get_height': (I,P)}),
        (gdk, {'gdk_cairo_set_source_pixbuf': (None,P,P,D,D)}),
        (cairo, {'cairo_save': (None,P), 'cairo_restore': (None,P), 'cairo_get_source': (P,P),
                 'cairo_set_source_rgba': (None,P,D,D,D,D), 'cairo_mask': (None,P,P)}),
    ):
        for name, signature in methods.items():
            method = getattr(lib,name)
            method.restype, method.argtypes = signature[0], signature[1:]

    # ==========================================
    # Function: Repaint a symbolic image on theme, state and scale changes.
    # Method: Center the retained image on whole pixels and keep the mask alive in the saved Cairo state.
    # ==========================================
    @C.CFUNCTYPE(I,P,P,P)
    def paint(widget, cr, unused):
        pixbuf = gtk.gtk_image_get_pixbuf(widget)
        if not pixbuf:
            return 0
        context = gtk.gtk_widget_get_style_context(widget)
        color = (D*4)()
        gtk.gtk_style_context_get_color(context,gtk.gtk_style_context_get_state(context),color)
        x = (gtk.gtk_widget_get_allocated_width(widget) - pixels.gdk_pixbuf_get_width(pixbuf)) // 2
        y = (gtk.gtk_widget_get_allocated_height(widget) - pixels.gdk_pixbuf_get_height(pixbuf)) // 2
        cairo.cairo_save(cr)
        gdk.gdk_cairo_set_source_pixbuf(cr,pixbuf,x,y)
        mask = cairo.cairo_get_source(cr)
        cairo.cairo_save(cr)
        cairo.cairo_set_source_rgba(cr,*color)
        cairo.cairo_mask(cr,mask)
        cairo.cairo_restore(cr)
        cairo.cairo_restore(cr)
        return 1

    return paint
