import pytest

import main


@pytest.mark.anyio
async def test_anonymous_route_boundary_inventory(qa):
    """Distinguish auth denial from pre-handler request validation explicitly."""
    public = {"/api/auth", "/api/offer"}
    stock = "00000000-0000-4000-8000-000000000033"
    protected = ("GET","POST","PUT","PATCH","DELETE")
    cases = 0
    for template, methods in main.app.openapi()["paths"].items():
        if not template.startswith("/api/") or template in public or template.startswith(("/api/legal/", "/api/checkout/")):
            continue
        for method in (m.upper() for m in methods if m.upper() in protected):
            path = template
            names=[a.split("}")[0] for a in path.split("{")[1:]]
            for name in names:
                arg=stock if name in {"payment_id","subscription_id","broadcast_id","link_id","asset_id","session_id","tariff_id"} else "1743"
                path=path.replace("{"+name+"}",arg)
            result=await qa.api.request(method,path,**({"json":{}} if method in {"POST","PUT","PATCH"} else {}))
            # 422 is INPUT-ONLY evidence, not proof auth ran.
            allowed={401,403,422}
            if template.startswith("/api/broadcasts/"):
                allowed.add(404)  # opaque absent resource; not counted as auth rejection
            assert result.status_code in allowed,(template,method,result.status_code,result.text[:180])
            cases+=1
    assert cases>=80


@pytest.mark.anyio
async def test_public_legal_and_webhook_unknown_provider(qa):
    for path in ("/legal/offer","/legal/platform","/api/legal/platform","/api/legal/offer","/offer","/api/offer"):
        assert (await qa.api.get(path)).status_code==200
    for path in ("/legal/no-such-audit-record", "/api/legal/no-such-audit-record"):
        assert (await qa.api.get(path)).status_code==404
    for path in ("/webhook/payments/unknown-fixture","/webhook/payments/unknown-fixture/",
                 "/webhook/payments/unknown-fixture/3731/",
                 "/webhook/max-payments/unknown-fixture/3732","/webhook/max-payments/unknown-fixture/3732/"):
        assert (await qa.api.post(path,json={})).status_code==403
    absent = "/api/checkout/00000000-0000-4000-8000-000000000033"
    assert (await qa.api.get(absent+"/media")).status_code in {404,422}
    assert (await qa.api.post(absent+"/pay",json={})).status_code in {404,422}



@pytest.mark.anyio
async def test_bad_json_gets_client_error_on_two_yookassa_ingresses(qa):
    for path in ("/webhook/payments/yookassa", "/webhook/billing/yookassa"):
        for body in ("{", "[]", '{"object": null}'):
            r=await qa.api.post(path,content=body,headers={"content-type":"application/json"})
            assert r.status_code==400,(path,r.status_code,r.text)