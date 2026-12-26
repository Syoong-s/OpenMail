"""Share the overview palette between native labels and the calendar canvas."""


# ==========================================
# Function: Resolve the five intensity levels for both the day cells and their key.
# Method: Blend the current accent with the calendar surface, reserving the first level for zero.
# ==========================================
def heat_colors(colors):
    from .appearance_theme import blend
    panel = colors['panel']
    empty = blend(panel, colors['text'], .073)
    return (empty, *(blend(panel, colors['accent'], amount) for amount in (.32, .54, .76, 1)))


# ==========================================
# Function: Style the mail overview with the same colors as other workspace panels.
# Method: Use a single summary strip and reserve saturated colors for activity, dates and live actions.
# ==========================================
def stylesheet(c):
    return """
#mail_activity, #mail_activity viewport { background: @tm_canvas; color: @tm_text; }
#mail_activity .activity-body { padding: 25px 32px 22px; }
.activity-title { font-size: 20px; color: @tm_text; font-weight: 700; }
.activity-muted, .activity-chip { font-size: 11px; color: @tm_dim; }
.activity-section { font-size: 14px; color: @tm_text; font-weight: 600; }
.activity-stats { padding: 13px 0; border: 1px solid @tm_faint; border-radius: 11px; background: @tm_panel; }
.activity-stat { padding: 0 18px; }
.activity-stat + .activity-stat { border-left: 1px solid @tm_faint; }
.activity-number { font-size: 22px; font-weight: 600; color: @tm_text; }
.activity-incoming { color: @tm_green; }
.activity-outgoing { color: @tm_blue; }
.activity-neutral { color: @tm_accent; }
.activity-calendar { padding: 16px 19px 13px; border: 1px solid @tm_faint; border-radius: 11px; background: @tm_panel; }
.activity-swatch { min-width: 10px; min-height: 10px; border-radius: 2px; }
.activity-node { min-width: 24px; min-height: 24px; padding: 1px; border-radius: 14px; font-size: 14px; font-weight: 600; }
.activity-node.activity-incoming { background: alpha(@tm_green,.12); }
.activity-node.activity-outgoing { background: alpha(@tm_blue,.12); }
.activity-connector { min-width: 1px; background: @tm_faint; }
button.activity-open { background: transparent; padding: 1px 8px 14px; margin: 0; border-radius: 8px; }
button.activity-open:hover { background: @tm_hover; }
.activity-author { font-size: 11px; color: @tm_muted; }
.activity-subject { font-size: 13px; font-weight: 500; color: @tm_text; }
.activity-subject.activity-unread { font-weight: 700; }
.activity-preview { font-size: 11px; color: @tm_dim; }
.activity-time { font-size: 10px; color: @tm_dim; }
#mail_activity button.activity-action { min-width: 22px; min-height: 22px; padding: 3px; }
#mail_activity button.activity-today { padding: 3px 10px; min-height: 22px; font-size: 11px; }
.activity-empty { padding: 35px 15px; }
.activity-empty-title { font-size: 15px; font-weight: 500; color: @tm_muted; }
.activity-footnote { font-size: 10px; color: @tm_dim; padding-top: 5px; }
button.activity-more { padding: 8px; color: @tm_muted; }
""" + ''.join(f'.activity-level-{index} {{ background: {color}; }}\n'
              for index, color in enumerate(heat_colors(c)))
