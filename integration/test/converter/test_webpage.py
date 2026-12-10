"""验证 HTML 正文选择、顺序及源码坐标。"""

import unittest
from importlib.util import find_spec

from integration.converter import WebParagraph, convert_html_to_markdown, extract_web_text


class WebpageTest(unittest.TestCase):
    """使用静态 HTML 验证正文提取和段落引用位置。"""

    @unittest.skipUnless(find_spec("markdownify") and find_spec("bs4"), "需要网页转换可选依赖")
    def test_mark_preserves_emphasis_without_source_style(self) -> None:
        """保留重点范围和普通斜体的区别，导读结束后正文退出引用。"""
        html = ('<blockquote>[!FOREWORD]<p>导读</p></blockquote>'
                '<p>正文<strong><mark class="accent" style="color:red">重点，</mark></strong>'
                '后文<em>斜体</em><s>删除</s></p>')
        self.assertEqual(convert_html_to_markdown(html),
                         '> [!FOREWORD]\n>\n> 导读\n\n正文**<mark>重点，</mark>**后文*斜体*~~删除~~')

    def test_main_retains_heading_and_source_coordinates(self) -> None:
        """选中 main 后保留其标题及嵌套 article，并记录首个文本块的坐标。"""
        html = (
            "<head><title>站点</title></head>\n"
            "<article><p>侧栏内容</p></article>\n"
            "<main><h1>报告</h1><nav><p>菜单</p></nav>\n"
            "  <article><p>现金<strong>流</strong> &amp; 收益</p>\n"
            "  <p>第二段<script>const label = '忽略'</script><br>换行</p></article></main>"
        )
        self.assertEqual(extract_web_text(html), (
            WebParagraph(1, "报告", 3, 10),
            WebParagraph(2, "现金流 & 收益", 4, 14),
            WebParagraph(3, "第二段 换行", 5, 5),
        ))

    def test_fallback_for_article_and_fragment(self) -> None:
        """优先使用有文字的 article，并兼容无语义容器和省略段落结束标签的片段。"""
        self.assertEqual(extract_web_text("站点<main></main><article><p>文章</article>"),
                         (WebParagraph(1, "文章", 1, 27),))
        self.assertEqual(extract_web_text("<div><p>甲<p>乙</div>"),
                         (WebParagraph(1, "甲", 1, 8), WebParagraph(2, "乙", 1, 12)))
        self.assertEqual(extract_web_text("<head><title>标题</title></head><nav>菜单</nav>"), ())
