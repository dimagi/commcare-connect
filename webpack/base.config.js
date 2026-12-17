const path = require('path');
const BundleTracker = require('webpack-bundle-tracker');
const MiniCssExtractPlugin = require('mini-css-extract-plugin');
const Dotenv = require('dotenv-webpack');

module.exports = {
  target: 'web',
  context: path.join(__dirname, '../'),
  entry: {
    dashboard: path.resolve(
      __dirname,
      '../commcare_connect/static/js/dashboard',
    ),
    vendors: path.resolve(__dirname, '../commcare_connect/static/js/vendors'),
    tailwind: path.resolve(__dirname, '../tailwind/tailwind.css'),
    mapbox: path.resolve(__dirname, '../commcare_connect/static/js/mapbox'),
    tomselect: path.resolve(
      __dirname,
      '../commcare_connect/static/js/tomselect.js',
    ),
    work_area_search: path.resolve(
      __dirname,
      '../commcare_connect/static/js/work_area_search.js',
    ),
    org_creation_wizard: path.resolve(
      __dirname,
      '../commcare_connect/static/js/org_creation_wizard.js',
    ),
    invite_workers: path.resolve(
      __dirname,
      '../commcare_connect/static/js/invite_workers.js',
    ),
    organization_profile: path.resolve(
      __dirname,
      '../commcare_connect/static/js/organization_profile.js',
    ),
    opportunity_setup_selects: path.resolve(
      __dirname,
      '../commcare_connect/static/js/opportunity_setup_selects.js',
    ),
  },
  output: {
    path: path.resolve(__dirname, '../commcare_connect/static/bundles/'),
    publicPath: '/static/bundles/',
    filename: 'js/[name]-bundle.js',
    chunkFilename: 'js/[name]-bundle.js',
  },
  plugins: [
    new BundleTracker({
      path: path.resolve(path.join(__dirname, '../')),
      filename: 'webpack-stats.json',
    }),
    new MiniCssExtractPlugin({ filename: 'css/[name].css' }),
    new Dotenv({ path: './.env' }),
  ],
  module: {
    rules: [
      {
        test: /\.[jt]s$/,
        exclude: /node_modules/,
        loader: 'babel-loader',
      },
      {
        test: /\.s?css$/i,
        use: [
          MiniCssExtractPlugin.loader,
          'css-loader',
          {
            loader: 'postcss-loader',
            options: {
              postcssOptions: {
                plugins: [
                  require('@tailwindcss/postcss'),
                  require('autoprefixer'),
                ],
              },
            },
          },
          'sass-loader',
        ],
      },
    ],
  },
  resolve: {
    modules: ['node_modules'],
    extensions: ['.js', '.jsx', '.ts'],
  },
  devtool: 'eval-cheap-source-map',
};
