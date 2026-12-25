from ..access import is_admin, key_sites

# a new tool stays hidden until listed
TOOLS = frozenset("""
get_sites get_search_traffic list_queries list_pages get_discover_traffic get_site_timeline
get_index_totals list_index_status get_site_setup list_sections list_topics
get_portfolios get_portfolio_report get_opportunities
get_report get_comparison get_sites_overview get_clarity_report get_opportunity_report get_indexing_report
list_sitemaps list_google_updates get_site_settings preview_rules list_saved_filters list_alert_events
get_email_prefs list_ai_runs get_ai_run list_setup_sites
get_keyword_detail list_tracked_keywords list_keyword_suggestions list_competitors get_competitor
list_competitor_changes get_competitor_change get_competitor_check
list_tasks create_task update_task delete_task
get_site_audit list_audit_problems start_site_audit set_audit_ignored
get_page_speed start_speed_check get_uptime update_uptime_settings
create_note update_note delete_note create_notes
create_section update_section delete_section reorder_sections
create_topic update_topic delete_topic reorder_topics
add_portfolio update_portfolio add_to_portfolio take_from_portfolio remove_portfolio update_migration
update_brand create_saved_filter update_saved_filter delete_saved_filter update_tracking_settings
inspect_urls update_indexing_settings add_sitemap update_sitemap delete_sitemap validate_sitemap refresh_sitemaps
add_action_item update_action_item delete_action_item
update_alert_settings run_alert_check update_email_prefs create_share_link delete_share_link
apply_ai_run run_quick_setup set_site_preferences choose_sites rename_site
add_tracked_keywords move_tracked_keywords delete_tracked_keywords set_keyword_volume
create_keyword_group update_keyword_group delete_keyword_group
accept_keyword_suggestions dismiss_keyword_suggestions
add_competitor update_competitor delete_competitor start_competitor_check monitor_own_site
set_change_reviewed add_competitor_exclusion delete_competitor_exclusion
list_editor_pages get_editor_page create_draft update_draft restore_draft delete_draft
list_client_reports create_client_report update_client_report delete_client_report
send_client_report skip_client_report
get_ai_answers get_ai_answer add_ai_questions delete_ai_question run_ai_questions update_ai_answers_settings
get_ai_bot_visits get_live_positions get_live_position start_position_check update_position_settings
""".split())


def offers(user, name, tool):
    if not is_admin(user) and (name not in TOOLS or tool["level"] == "full"):
        return False
    # account-wide changes need every site
    if key_sites(user) is not None and tool["write"]:
        return "domain" in tool["inputSchema"]["required"]
    return True
