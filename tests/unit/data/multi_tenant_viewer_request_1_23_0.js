import cf from 'cloudfront';
const kvs = cf.kvs();
async function handler(event) {
    var request = event.request;

    var host = request.headers.host ? request.headers.host.value : '';
    try {
        var primary = await kvs.get(host);
        if (primary) {
            var query = '';
            var names = Object.keys(request.querystring || {});
            if (names.length > 0) {
                query = '?' + names.map(function (n) {
                    return n + '=' + request.querystring[n].value;
                }).join('&');
            }
            return {
                statusCode: 301,
                statusDescription: 'Moved Permanently',
                headers: { location: { value: 'https://' + primary + request.uri + query } }
            };
        }
    } catch (err) {
        // No entry for this host: serve the request.
    }

    var uri = request.uri;
    if (uri.endsWith('/')) {
        request.uri = uri + 'index.html';
    } else if (!uri.includes('.')) {
        request.uri = uri + '/index.html';
    }
    return request;
}
