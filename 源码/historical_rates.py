"""Dated, bounded standard text API price schedules, USD per million tokens."""
from datetime import date, datetime, timezone

CHANGELOG = "https://developers.openai.com/api/docs/changelog"
GPT56 = "https://openai.com/index/gpt-5-6/"
GPT62 = "https://openai.com/index/introducing-gpt-6-2-astra-sol/"
GPT63 = "https://openai.com/index/introducing-gpt-6-3-astra/"
ASTRA63_CHECKED = "2026-12-12"
GPT6 = "https://openai.com/index/gpt-6-astra/"
GPT55 = "https://openai.com/index/introducing-gpt-5-5/"
CLAUDE_1M = "https://claude.com/resources/articles/1m-context-ga"
CLAUDE_LIST = "https://www-cdn.anthropic.com/files/4zrzovbb/website/3684c2faafb97418665782cea0001f439f74b1d2.pdf"
DS_LAUNCH = "https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg"
DS_PRICES = "https://api-docs.deepseek.com/quick_start/pricing/"
AUDITED_THROUGH = "2026-12-09"
# Public API launch confirmed by the November 17 entries in the OpenAI API changelog.
RELEASES = {model: ("2026-11-17", CHANGELOG) for model in ("gpt-6.2-astra", "gpt-6.2-sol")}
RELEASES["gpt-6.3-astra"] = ("2026-12-11", CHANGELOG)


def schedules(seeds):
    rows = []

    def add(model, start, end, source, rates, long=None, **extra):
        # Explicit numerical values; a refreshed price must never mutate these rows.
        row = {**seeds[model], **{k:None for k in ("input","cached","output","write5","write1h","write30","write12h")},
               **rates, "long":long, "url":source, "checked":AUDITED_THROUGH,
               "effectiveFrom":start, "effectiveTo":end, **extra}
        rows.append(row)

    def openai(model, start, end, source, in_price, cached, out, supports_write=True):
        rates = dict(input=in_price, cached=cached, output=out)
        if supports_write:
            rates["write30"] = in_price * 1.25
        # 12-hour retention launched Oct 20. Keep uncertain transition day unpriced
        # for this SKU; other counters still use the announced short/long rates.
        intervals = [(start,end, start > "2026-10-20")]
        if supports_write and start <= "2026-10-20" < end:
            intervals = [(start,"2026-10-20",False),("2026-10-21",end,True)]
        for a,b,extended in intervals:
            band = rates.copy()
            if supports_write and extended:
                band["write12h"] = in_price * 2.5
            longer = {k: v * (1.5 if k=="output" else 2) for k,v in band.items()}
            add(model,a,b,source,band,longer,
                termsUrl="https://developers.openai.com/api/docs/models/"+model)

    end = AUDITED_THROUGH
    # This launch post covers just Astra 6.3. Do not extend the other schedules.
    add("gpt-6.3-astra", RELEASES["gpt-6.3-astra"][0], ASTRA63_CHECKED, GPT63,
        dict(input=8, cached=.4, output=40, write30=10, write12h=20),
        dict(input=16, cached=.8, output=60, write30=20, write12h=40),
        checked=ASTRA63_CHECKED, termsUrl="https://developers.openai.com/api/docs/models/gpt-6.3-astra")
    openai("gpt-6.2-sol","2026-11-17",end,GPT62,2,.1,10)
    openai("gpt-6.2-astra","2026-11-17",end,GPT62,8,.4,40)
    openai("gpt-6.1-sol","2026-09-29",end,CHANGELOG,2,.1,10)
    openai("gpt-6.1-terra","2026-10-26",end,
           "https://help.openai.com/en/articles/9624314-model-release-notes",1,.05,5)
    openai("gpt-6-astra","2026-09-03",end,GPT6,10,1,50)
    openai("gpt-6-sol","2026-09-22",end,CHANGELOG,2,.2,10)
    openai("gpt-5.5","2026-04-24",end,GPT55,5,.5,30,False)
    # No effective UTC instant was published for these US-calendar-day cuts.
    # Reserve the transition dates on either side of Shanghai midnight for review.
    openai("gpt-5.6-sol","2026-07-09","2026-08-20",GPT56,5,.5,30)
    openai("gpt-5.6-sol","2026-08-23","2026-11-21",CHANGELOG,4,.4,20)
    openai("gpt-5.6-terra","2026-07-09","2026-07-29",GPT56,2.5,.25,15)
    openai("gpt-5.6-terra","2026-08-01",end,
           "https://openai.com/index/advancing-the-price-performance-frontier-with-gpt-5-6/",2,.2,12)
    for model,base,out in [("claude-sonnet-4-6",3,15),("claude-opus-4-6",5,25)]:
        add(model,"2026-03-13","2026-05-26",CLAUDE_1M,dict(input=base,output=out))
        add(model,"2026-05-27",end,CLAUDE_LIST,dict(input=base,output=out,cached=base*.1,
            write5=base*1.25,write1h=base*2))
    add("deepseek-flash","2026-09-10",end,DS_LAUNCH,
        dict(input=.15,cached=.003,output=.6),peak=dict(input=.3,cached=.006,output=1.2))
    return rows


def flash_period(stamp):
    """Return the applicable price band, or None if the timestamp/holiday is unknown."""
    try:
        if isinstance(stamp, (int,float)):
            stamp = datetime.fromtimestamp(stamp,timezone.utc)
        else:
            stamp = datetime.fromisoformat(str(stamp).replace("Z","+00:00"))
        if stamp.tzinfo is None:
            return None
        utc = stamp.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    if utc < datetime(2026,9,10,4,tzinfo=timezone.utc):
        return None
    if utc.weekday()>=5 or not (1<=utc.hour<4 or 6<=utc.hour<10):
        return "offPeak"
    # State Council holiday calendar; the peak windows are on the same date in Shanghai.
    # https://www.gov.cn/gongbao/2025/issue_12406/material/gwygb202532.pdf
    if utc.year != 2026:
        return None
    if date(2026,9,25)<=utc.date()<=date(2026,9,27) or date(2026,10,1)<=utc.date()<=date(2026,10,7):
        return "offPeak"
    return "peak"

