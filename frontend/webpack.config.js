// Builds the web UI into dist/, which the backend serves (STATIC_DIR).
// `npm start` runs a dev server on :9000 that sends /api and /auth to the backend on :8080.
const path = require("path");
const HtmlWebpackPlugin = require("html-webpack-plugin");
const MiniCssExtractPlugin = require("mini-css-extract-plugin");
const CopyWebpackPlugin = require("copy-webpack-plugin");

module.exports = (env, argv) => {
  const prod = argv.mode === "production";
  return {
    entry: "./src/index.tsx",
    output: {
      path: path.resolve(__dirname, "dist"),
      filename: prod ? "assets/[name].[contenthash:8].js" : "assets/[name].js",
      assetModuleFilename: "assets/[name].[contenthash:8][ext]",
      publicPath: "/",
      clean: true,
    },
    // No eval() in any build: the backend's Content Security Policy forbids it.
    devtool: prod ? false : "source-map",
    resolve: { extensions: [".tsx", ".ts", ".js"] },
    module: {
      rules: [
        { test: /\.tsx?$/, use: "ts-loader", exclude: /node_modules/ },
        {
          test: /\.css$/,
          use: [
            prod ? MiniCssExtractPlugin.loader : "style-loader",
            {
              loader: "css-loader",
              // PatternFly's font files are not bundled: the UI uses the system fonts (src/app.css).
              options: { url: { filter: (url) => !/\.(woff2?|ttf|otf|eot)$/.test(url.split("?")[0]) } },
            },
          ],
        },
        { test: /\.(svg|png|jpe?g|gif)$/, type: "asset/resource" },
      ],
    },
    plugins: [
      new HtmlWebpackPlugin({ template: "public/index.html", favicon: false }),
      new CopyWebpackPlugin({
        patterns: [
          { from: "../brand/favicon.svg", to: "favicon.svg" },
          { from: "../brand/favicon-32.png", to: "favicon-32.png" },
          { from: "../brand/favicon-192.png", to: "favicon-192.png" },
          // The masthead is dark in both themes: always the light-on-dark icon there.
          { from: "../brand/icon-dark.svg", to: "masthead-icon.svg" },
        ],
      }),
      ...(prod ? [new MiniCssExtractPlugin({ filename: "assets/[name].[contenthash:8].css" })] : []),
    ],
    optimization: { splitChunks: { chunks: "all" } },
    performance: { maxEntrypointSize: 2_000_000, maxAssetSize: 2_000_000 },
    devServer: {
      port: 9000,
      historyApiFallback: true,
      proxy: [{ context: ["/api", "/auth"], target: "http://127.0.0.1:8080" }],
    },
  };
};
