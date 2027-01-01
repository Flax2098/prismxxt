from studyflow.core.text import clean_course_title, clean_display_text


def test_clean_display_text_removes_html_and_malformed_leading_font_fragment():
    assert clean_display_text("<font color=Red>课程名称</font>") == "课程名称"
    assert clean_display_text("font color=Red>课程名称</font>") == "课程名称"
    assert clean_display_text("&lt;font color=Red&gt;课程名称&lt;/font&gt;") == "课程名称"


def test_clean_course_title_removes_field_prefix_but_keeps_ordinary_english_title():
    assert clean_course_title("courseName: 高等数学") == "高等数学"
    assert clean_course_title("课程名称=大学英语") == "大学英语"
    assert clean_course_title("English Literature") == "English Literature"
