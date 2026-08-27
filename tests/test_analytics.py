from app.analytics import calculate_cache_hit_rate,cost_capability,merge_model_stats,merge_trend_buckets,select_recommended_model
from app.models import ModelUsageStat,TokenTrendPoint


def model_row(provider,model,requests,tokens,actual,standard,group,label="credits"):
    return ModelUsageStat(provider=provider,provider_name=provider,model=model,requests=requests,total_tokens=tokens,actual_cost=actual,standard_cost=standard,cost_group=group,currency_label=label)


def trend_row(provider,date,input_tokens,output_tokens,cache_read,cache_create,actual,standard,group):
    return TokenTrendPoint(provider=provider,provider_name=provider,date=date,input_tokens=input_tokens,output_tokens=output_tokens,cache_read_tokens=cache_read,cache_creation_tokens=cache_create,actual_cost=actual,standard_cost=standard,cost_group=group,currency_label="credits")


def test_cache_hit_rate_matches_uu_formula():
    result=calculate_cache_hit_rate(input_tokens=796,cache_read_tokens=384,cache_creation_tokens=0); assert round(result,1)==32.5; assert calculate_cache_hit_rate(input_tokens=0,cache_read_tokens=0,cache_creation_tokens=0)==0


def test_merge_model_stats_merges_same_model_and_keeps_cost_groups_separate():
    items=merge_model_stats([model_row("uuapi","gpt-x",2,100,1.0,2.0,"uuapi"),model_row("yundu","gpt-x",3,200,3.0,5.0,"yundu"),model_row("mytokk","gpt-y",1,50,None,1.0,"mytokk")]); gpt_x=next(item for item in items if item["model"]=="gpt-x"); assert gpt_x["requests"]==5; assert gpt_x["total_tokens"]==300; assert [cost["group"] for cost in gpt_x["costs"]]==["uuapi","yundu"]; gpt_y=next(item for item in items if item["model"]=="gpt-y"); assert gpt_y["costs"][0]["actual"] is None


def test_same_cost_group_with_missing_cost_stays_unknown_not_zero():
    items=merge_model_stats([model_row("a","gpt-x",1,10,1.0,2.0,"USD","USD"),model_row("b","gpt-x",1,20,None,3.0,"USD","USD")]); cost=items[0]["costs"][0]; assert cost["actual"] is None; assert cost["standard"]==5.0; assert cost_capability(items)["comparable"] is False


def test_merge_trend_recalculates_cache_hit_after_token_sum_and_sorts_buckets():
    items=merge_trend_buckets([trend_row("a","2026-08-27 02:00",100,5,100,0,1.0,2.0,"USD"),trend_row("a","2026-08-27 01:00",100,5,0,0,1.0,2.0,"USD"),trend_row("b","2026-08-27 01:00",0,5,100,0,2.0,3.0,"USD")]); assert [item["date"] for item in items]==["2026-08-27 01:00","2026-08-27 02:00"]; first=items[0]; assert first["input_tokens"]==100; assert first["cache_read_tokens"]==100; assert first["cache_hit_rate"]==50.0; assert first["costs"][0]["actual"]==3.0


def test_select_recommended_model_priority():
    items=[{"model":"alpha","total_tokens":100},{"model":"beta","total_tokens":500}]; assert select_recommended_model(items,configured_model="alpha",latest_model="beta")=="alpha"; assert select_recommended_model(items,configured_model="missing",latest_model="alpha")=="alpha"; assert select_recommended_model(items,configured_model=None,latest_model="missing")=="beta"; assert select_recommended_model([],configured_model="alpha",latest_model="beta") is None
